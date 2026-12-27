"""经真实成片、审核签字和质检后出包。检测复用、越权、并发失效与文件内容。"""
import errno
import hashlib
import io
import json
import zipfile
from contextlib import contextmanager

import pytest

from composition import delivery, delivery_media, subtitles
from db import get_conn
from repositories import deliveries
from repositories.jobs import jobs
from test_audio import _make_clip
from test_audio_mix import sound
from test_composition import _has_ffmpeg, _signed, stage  # noqa: F401
from test_composition_binding import _render
from test_composition_quality import cut  # noqa: F401
from test_production_handoffs import sign

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要本机 FFmpeg")


def inspect(c, url):
    r = c.get(url + "/delivery")
    assert r.status_code == 200, r.text
    return r.json()


def progress(c, pid, job):
    data = c.get(f"/api/projects/{pid}/production?episode_id={job['episode_id']}&include_shot_tasks=true").json()
    assert data["board"]["stages"][-1]["label"] == "目标版签字"
    return data["overview"]["current"]


def approve(c, url):
    report = c.post(url + "/quality").json()["report"]
    assert not report["errors"], report
    if report["warnings"]:
        result = c.post(url + "/quality/confirm", json={"token": report["token"], "reason": "测试色块保持静止"})
        assert result.status_code == 200, result.text


@pytest.fixture
def film(stage, as_role):
    data = _signed(stage)
    c = as_role("editor")
    pid, eid = data["project_id"], data["episode_id"]
    base = f"/api/projects/{pid}"
    cue = "1\n00:00:00,001 --> 00:00:00,750\n海浪，远处\n"
    path = c.post(base + "/composition-subtitles", files={"file": ("sea.srt", cue.encode())}).json()["generated_path"]
    clip = _make_clip(c, pid, eid, data["shot_ids"][0], "dialogue", "海浪").json()
    reply = c.post(f"/api/audio-clips/{clip['id']}/upload", files={"file": ("clip.wav", sound(), "audio/wav")})
    assert reply.status_code == 200, reply.text
    comp = c.post(base + "/compositions", json={"episode_id": eid, "fps": 24, "width": 640, "height": 360,
                                               "sidecar_path": path, "audio_gains_db": {"dialogue": -2}}).json()
    media = _render(comp)
    return c, pid, jobs.get(comp["job_id"]), f"/api/compositions/{comp['id']}", media


@pytest.fixture
def ready(film):
    c, pid, job, url, media = film
    approve(c, url)
    sign(c, pid, job, "approved")
    view = inspect(c, url)
    assert not view["blockers"], view
    return c, pid, job, url, media, {"proof": view["proof"]}


def test_package_uses_whole_signature_and_current_report(cut, as_role):
    c, pid, _, comp, quality_url, _, _ = cut
    url = quality_url.removesuffix("/quality")
    job = jobs.get(comp["job_id"])
    state = inspect(c, url)
    assert not state["signed"] and not state["quality"]
    assert c.post(url + "/deliveries", json={"proof": state["proof"]}).status_code == 409
    sign(c, pid, job, "approved")
    before = progress(c, pid, job)
    assert before["delivered"] and before["quality_status"] == state["quality_status"] == "unchecked"
    assert before["package_revision"] is None
    report = c.post(url + "/quality").json()["report"]
    pending = inspect(c, url)
    assert pending["signed"] and pending["blockers"] and report["warnings"]
    assert progress(c, pid, job)["quality_status"] == pending["quality_status"] == "pending"
    approve(c, url)
    assert progress(c, pid, job)["quality_status"] == inspect(c, url)["quality_status"] == "passed"
    assert c.post(url + "/deliveries", json={"proof": pending["proof"]}).status_code == 409
    proof = inspect(c, url)["proof"]
    assert as_role("viewer").post(url + "/deliveries", json={"proof": proof}).status_code == 403
    assert as_role("outsider").get(url + "/delivery").status_code == 404
    for invalid in ({"stems": ["music"]}, {"profiles": ["4k"]}, {"path": "/tmp/out"}, {"mix": "true"}):
        assert c.post(url + "/deliveries", json={"proof": proof, **invalid}).status_code == 422


def test_media_manifest_reuse_and_audit(ready, as_role):
    c, pid, job, url, media, form = ready
    form.update(subtitles=["vtt", "srt"], mix=True, stems=["dialogue"], profiles=["portrait", "review"])
    res = c.post(url + "/deliveries", json=form)
    assert res.status_code == 200, res.text
    first = res.json()
    assert first["revision"] == 1 and not first["reused"]
    assert progress(c, pid, job)["package_revision"] == 1
    again = c.post(url + "/deliveries", json=dict(form, profiles=["review", "portrait"])).json()
    assert again["reused"] and again["id"] == first["id"]
    href = f"/api/deliveries/{first['id']}/package.zip"
    assert as_role("outsider").get(href).status_code == 404
    raw = c.get(href)
    assert hashlib.sha256(raw.content).hexdigest() == first["sha256"]
    with zipfile.ZipFile(io.BytesIO(raw.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest == first["manifest"] and "交付清单.txt" in archive.namelist()
        assert archive.read("video/master.mp4") == media.read_bytes()
        assert len(manifest["files"]) == 7
        for item in manifest["files"]:
            value = archive.read(item["path"])
            assert len(value) == item["bytes"] and hashlib.sha256(value).hexdigest() == item["sha256"]
        for ext in ("srt", "vtt"):
            assert subtitles.cue_intervals(archive.read("subtitles/master." + ext).decode())[0][0]["start_ms"] == 1
        assert archive.read("audio/dialogue.wav")[:4] == b"RIFF"
        assert next(f for f in manifest["files"] if "portrait" in f["path"])["height"] == 1920
    other = c.post(url + "/deliveries", json={"proof": form["proof"], "label": "母版"}).json()
    assert other["revision"] == 2 and c.get(href).content == raw.content
    assert [p["revision"] for p in inspect(c, url)["history"]] == [2, 1]
    assert progress(c, pid, job)["package_revision"] == 2
    sign(c, pid, job, "returned")
    returned = progress(c, pid, job)
    assert not returned["delivered"] and returned["package_revision"] == 2
    assert c.get(href).status_code == c.post(url + "/deliveries", json=form).status_code == 409


def test_changed_during_render_never_publishes(ready, monkeypatch):
    c, pid, job, url, _, form = ready
    original = delivery_media.build

    def changed(*args):
        path = original(*args)
        sign(c, pid, job, "returned")
        return path

    monkeypatch.setattr(delivery_media, "build", changed)
    assert c.post(url + "/deliveries", json=form).status_code == 409
    assert not inspect(c, url)["history"]
    assert not list(delivery._folder(pid, job["episode_id"]).iterdir())


def test_archived_digest_and_series_cleanup(ready):
    c, pid, job, url, _, form = ready
    saved = c.post(url + "/deliveries", json=form).json()
    path = delivery._archive(deliveries.get(saved["id"]))
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    assert c.get(f"/api/deliveries/{saved['id']}/package.zip").status_code == 409
    assert c.post(url + "/deliveries", json=form).status_code == 409
    assert c.delete(f"/api/episodes/{job['episode_id']}").status_code in (200, 204)
    assert not path.exists() and deliveries.get(saved["id"]) is None


def test_older_requires_conscious_choice_and_target(ready):
    c, pid, job, url, _, form = ready
    assert c.post(f"/api/projects/{pid}/compositions", json={"episode_id": job["episode_id"]}).status_code == 201
    assert c.post(url + "/deliveries", json=form).status_code == 409
    form["proof"] = inspect(c, url)["proof"]
    assert c.post(url + "/deliveries", json=form).status_code == 409
    form["allow_older"] = True
    assert c.post(url + "/deliveries", json=form).status_code == 200
    current = progress(c, pid, job)
    assert current["target_composition_id"] != int(url.split("/")[-1])
    assert not current["delivered"] and current["package_revision"] is None
    assert current["quality_status"] == "unavailable"
    with get_conn() as db:
        db.execute("UPDATE project SET delivery_mode='animatic' WHERE id=?", (pid,))
    assert inspect(c, url)["blockers"]
    assert progress(c, pid, job)["target_version"] == 0
    assert c.post(url + "/deliveries", json=form).status_code == 409


def test_工作台质检匹配快照与同源批次(ready):
    c, pid, job, url, _, form = ready
    saved = c.post(url + "/deliveries", json=form).json()
    with get_conn() as db:
        db.execute("UPDATE composition SET params_json=params_json||' ' WHERE id=?", (saved["composition_id"],))
        db.execute("UPDATE delivery_package SET manifest_json=json_set(manifest_json,'$.source_sha256','other') WHERE id=?",
                   (saved["id"],))
    summary = progress(c, pid, job)
    assert summary["delivered"] and summary["quality_status"] == inspect(c, url)["quality_status"] == "stale"
    assert summary["package_revision"] is None


def test_无完整解码不显示通过且跨项目卡只读签字(ready, monkeypatch):
    from composition import quality
    from repositories.production import production

    c, pid, job, url, _, _ = ready
    with get_conn() as db:
        db.execute("""UPDATE composition_quality SET report_json=json_set(report_json,'$.metrics.decoded',0)
                      WHERE composition_id=?""", (int(url.split("/")[-1]),))
    assert progress(c, pid, job)["quality_status"] == inspect(c, url)["quality_status"] == "failed"
    assert inspect(c, url)["blockers"]
    rows = production.delivery_candidates(pid, with_evidence=False)
    assert rows and all("timeline_json" not in r.keys() and "quality_snapshot" not in r.keys() for r in rows)
    monkeypatch.setattr(quality, "report_matches", lambda *_: pytest.fail("项目卡不查报告"))
    card, = c.get("/api/project-cards", params={"ids": pid}).json()
    assert card["label"] == "目标版签字" and card["delivered"] == card["episodes"] == 1


def test_issue_on_current_media_and_limited_concurrency(ready):
    from services.artifact_state import artifact_version

    c, pid, job, url, _, form = ready
    assert delivery._BUSY.acquire(False)
    try:
        assert c.post(url + "/deliveries", json=form).status_code == 409
    finally:
        delivery._BUSY.release()
    with get_conn() as db:
        db.execute("""INSERT INTO review_issue(project_id,job_id,base_version,artifact_index,start_ms,x,y,note)
                   VALUES(?,?,?,0,0,0.1,0.5,'音画不一致')""", (pid, job["id"], artifact_version(job)))
    assert inspect(c, url)["pending"] == 1
    assert c.post(url + "/deliveries", json=form).status_code == 409


@pytest.mark.parametrize("failure", ["disk", "rename"])
def test_interrupted_package_has_no_entry_or_partial_archive(ready, failure, monkeypatch):
    c, pid, job, url, _, form = ready

    def fail(*args):
        raise OSError(errno.ENOSPC, "测试磁盘不足")

    with monkeypatch.context() as mp:
        if failure == "disk":
            mp.setattr(delivery_media, "build", fail)
        else:
            mp.setattr(delivery.os, "rename", fail)
        assert c.post(url + "/deliveries", json=form).status_code == 507
    assert not inspect(c, url)["history"]
    assert not list(delivery._folder(pid, job["episode_id"]).iterdir())
    assert c.post(url + "/deliveries", json=form).json()["revision"] == 1


def test_failed_database_commit_removes_only_new_package(ready, monkeypatch):
    c, pid, job, url, _, form = ready
    first = c.post(url + "/deliveries", json=form).json()
    original = delivery._archive(deliveries.get(first["id"]))
    saved = original.read_bytes()
    real = delivery.transaction

    @contextmanager
    def interrupted():
        with real() as conn:
            yield conn
            assert len(list(original.parent.glob("*.zip"))) == 2
            raise OSError(errno.ENOSPC, "测试提交前磁盘空间耗尽")

    with monkeypatch.context() as mp:
        mp.setattr(delivery, "transaction", interrupted)
        assert c.post(url + "/deliveries", json=dict(form, label="补交")).status_code == 507
    assert list(original.parent.iterdir()) == [original] and original.read_bytes() == saved
    assert [p["revision"] for p in inspect(c, url)["history"]] == [1]
    assert c.post(url + "/deliveries", json=dict(form, label="补交")).json()["revision"] == 2


def test_caption_end_uses_shorter_video_or_container_and_keeps_legacy(film, monkeypatch):
    c, _, _, url, _ = film
    original = delivery_media.validators.inspect

    def inspect_with_limits(*args, **kwargs):
        info = original(*args, **kwargs)
        if kwargs.get("timings"):
            info.update(duration_ms=container, video_duration_ms=picture)
        return info

    monkeypatch.setattr(delivery_media.validators, "inspect", inspect_with_limits)
    for picture, container, overflow in [(749, 750, True), (750, 749, True), (750, 750, False), (None, 750, False)]:
        report = c.post(url + "/quality").json()["report"]
        assert any(f["code"] == "overflow" for f in report["findings"]) is overflow
        view = inspect(c, url)
        assert view["caption_source"] == ("invalid" if overflow else "sidecar")
