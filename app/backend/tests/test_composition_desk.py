"""成片桌面工作版。先试算，再按同一份快照提交。"""
import io
import subprocess
import zipfile

import pytest

import jobfiles
import worker
from composition import service
from repositories.compositions import compositions
from test_composition import WID, _has_ffmpeg, _signed, _subtitle, stage  # noqa: F401
from test_composition_incremental import render, replace_last

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")
SRT = "1\n00:00:00,125 --> 00:00:00,940\n海浪声\n"


@pytest.fixture
def desk(stage, as_role):  # noqa: F811
    pid = stage["project_id"]
    return (_signed(stage), as_role("editor"), f"/api/projects/{pid}",
            {"episode_id": stage["episode_id"], "width": 640, "height": 360, "fps": 24})


def test_preview_reuse_and_stale_digest(desk):
    data, c, root, form = desk
    assert c.post(root + "/composition-plan", json=form).json()["render"]["mode"] == "full"
    assert compositions.next_version(data["episode_id"]) == 1
    base = render(data)
    before = c.post(root + "/composition-plan", json=form).json()
    assert before["render"]["encoded"] == []
    replace_last(data)
    stale = c.post(root + "/compositions", json=dict(form, expected_timeline=before["digest"]))
    assert stale.status_code == 409 and compositions.next_version(data["episode_id"]) == 2
    after = c.post(root + "/composition-plan", json=form).json()
    assert after["render"]["base_id"] == base["id"] and after["render"]["reused"] == [1]
    assert after["render"]["encoded"] == [2]
    assert render(data, expected_timeline=after["digest"])["render"] == after["render"]


def test_full_is_explicit_and_still_reusable(desk):
    data, c, root, form = desk
    render(data)
    forced = c.post(root + "/composition-plan", json=dict(form, force_full=True)).json()
    assert forced["render"] == {"mode": "full", "reason": "已指定整片重算"}
    assert render(data, force_full=True, expected_timeline=forced["digest"])["render"] == forced["render"]
    assert render(data)["render"]["base_version"] == 2


def test_edited_subtitle_frozen_and_packaged(desk):
    data, c, root, form = desk
    upload = c.post(root + "/composition-subtitles", files={"file": ("cue.srt", SRT.encode())})
    path = upload.json()["generated_path"]
    cue = {"start_ms": 125, "end_ms": 940, "text": "海浪声"}
    result = c.get(root + "/composition-subtitles/download", params={"path": path, "cues": "true"})
    assert result.json()["cues"] == [cue]
    form["sidecar_path"] = path
    plan = c.post(root + "/composition-plan", json=form).json()
    assert plan["titles"] == "package"
    result = c.post(root + "/compositions", json=dict(form, expected_timeline=plan["digest"]))
    assert result.status_code == 201, result.text
    job = result.json()
    assert job["timeline"]["package_cues"] == [cue] and not job["subtitles"]
    jobfiles.resolve_subtitle(data["project_id"], path).unlink()
    assert worker.run_once(WID) == job["job_id"]
    assert service.view(job["id"])["status"] == "succeeded"
    bundle = c.get(f"/api/compositions/{job['id']}/export-bundle.zip")
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as z:
        srt, = [p for p in z.namelist() if p.endswith(".srt")]
        assert "海浪声" in z.read(srt).decode("utf-8-sig")


def test_invalid_sidecar_is_blocked(desk, fresh_project):
    data, c, root, form = desk
    foreign = _subtitle(fresh_project("editor"), SRT)
    late = _subtitle(data["project_id"], SRT.replace("00:00:00,940", "00:00:15,000"))
    local = _subtitle(data["project_id"], SRT)
    for spec in (dict(sidecar_path=foreign), dict(sidecar_path=late), dict(sidecar_path=local, subtitle_path=local)):
        for route in ("/composition-plan", "/compositions"):
            assert c.post(root + route, json={**form, **spec}).status_code == 422
    assert compositions.next_version(data["episode_id"]) == 1


def test_cut_binding_is_shared_with_audio_desk(desk):
    data, c, root, form = desk
    url = f"{root}/episodes/{data['episode_id']}/audio/desk"
    before = c.get(url).json()
    row = before["shots"][1]
    pick = row["binding"]
    clip = {"selection": {"job_id": pick["job_id"], "artifact_version": pick["version"],
                          "artifact_index": pick["index"], "review_id": row["review_id"]},
            "expected_revision": row["shot_revision"], "trim_in_ms": 100, "transition": "crossfade"}
    url_cut = f"/api/shots/{row['shot_id']}/cut"
    assert c.put(url_cut, json=clip).status_code == 200
    assert c.put(url_cut, json=clip).status_code == 409
    after = c.get(url).json()
    assert after["shots"][1]["duration_ms"] == row["raw_duration_ms"] - 100
    plan = c.post(root + "/composition-plan", json=form).json()
    assert after["total_ms"] == plan["duration_ms"] < before["total_ms"] - 100
    assert "转场" in plan["render"]["reason"]


@pytest.mark.parametrize("source_ms", [220, 1550])
def test_mix_pads_or_trims_by_sample_count(tmp_path, monkeypatch, source_ms):
    """限幅器尾部可能没有时间戳。短轨有限补齐、长轨截断，均须在片尾停止。"""
    from composition import encoding
    from config import FFMPEG_BIN
    from test_audio_mix import sound

    wav = tmp_path / "test.wav"
    wav.write_bytes(sound(330, source_ms))
    monkeypatch.setattr(encoding.validators, "resolve_timeline_audio", lambda *_: wav)
    args, _, _ = encoding.audio_args({"project_id": 1, "audio": [
        {"clip_id": 1, "kind": "music"}, {"clip_id": 2, "kind": "dialogue", "start_ms": 125, "duration_ms": source_ms},
    ]}, video_inputs_count=0, bgm_ducking=True, independent_levels=True, total_ms=1001)
    graph = args[-1]
    assert "apad=whole_len=48048" in graph and "atrim=end_sample=48048" in graph
    proc = subprocess.run([FFMPEG_BIN, "-nostdin", "-v", "error", *args, "-map", "[a]",
                           "-f", "s16le", "pipe:1"], check=True, capture_output=True, timeout=8)
    assert len(proc.stdout) == 48048 * 2 * 2
    assert any(proc.stdout[:24000])
    assert any(proc.stdout[-4800:]) == (source_ms > 1001)


def test_crossfade_after_hard_cut(desk):
    from db import get_conn
    from repositories.content import shots
    from test_composition import _approve, _clip

    data, _, _, _ = desk
    pid, eid, uid = data["project_id"], data["episode_id"], data["user_id"]
    sid = shots.create(eid, "第三镜", "", 1.0, [])["id"]
    _approve(_clip(pid, eid, sid, uid, "yellow"), pid, uid)
    with get_conn() as conn:
        conn.execute("UPDATE shot SET transition='crossfade' WHERE id=?", (sid,))
    take = service.create(pid, eid, uid, params={"width": 640, "height": 360, "fps": 24})
    assert worker.run_once(WID) == take["job_id"]
    view = service.view(take["id"])
    assert view["status"] == "succeeded", view["error_message"]
    lengths = [s["duration_ms"] for s in view["timeline"]["shots"]]
    expected = sum(lengths) - min(300, min(lengths[1:]) // 4)
    assert view["total_duration_ms"] == expected
    assert abs(view["duration_ms"] - expected) < 43
