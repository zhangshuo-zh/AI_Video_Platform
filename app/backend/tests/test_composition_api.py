"""成片中心接口（阶段 D）：201／幂等／422 点名／权限边界。

真实 FFmpeg 合成的那一半在 test_composition.py；这一份只盯接口契约：
状态码、返回字段、幂等重放，以及"看不见的项目回 404"这条老规矩。
前置数据复用 test_composition 的 `stage`（两镜真片段 + 两张审核签字）。
"""
from __future__ import annotations

import uuid
from urllib.parse import quote

import pytest

from repositories.projects import projects as project_repo
from test_composition import _approve, _clip, _has_ffmpeg, stage  # noqa: F401 —— stage 是夹具

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="本机没有 ffmpeg")


def _signed(stage_fixture) -> None:
    for job in stage_fixture["jobs"]:
        _approve(job, stage_fixture["project_id"], stage_fixture["user_id"])


def test_创建列表详情与权限(as_role, people, stage):  # noqa: F811
    _signed(stage)
    pid = stage["project_id"]
    editor = as_role("editor")

    body = {"episode_id": stage["episode_id"], "width": 640, "height": 360,
            "fps": 24, "idempotency_key": f"api-{uuid.uuid4().hex[:8]}"}
    created = editor.post(f"/api/projects/{pid}/compositions", json=body)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["version"] == 1 and row["job_id"]
    assert row["episode_seq"] == 1
    assert row["shot_count"] == 2
    assert row["timeline"]["shots"][0]["video"]["review"] == "approved"

    listing = editor.get(f"/api/projects/{pid}/compositions")
    assert listing.status_code == 200
    assert [r["id"] for r in listing.json()] == [row["id"]]

    detail = editor.get(f"/api/compositions/{row['id']}")
    assert detail.status_code == 200
    assert detail.json()["job_id"] == row["job_id"]

    # viewer 被加成协作人后读得到（job:read），但发不起（没有 job:submit）
    project_repo.add_member(pid, people["viewer"]["id"], people["editor"]["id"])
    viewer = as_role("viewer")
    assert viewer.get(f"/api/projects/{pid}/compositions").status_code == 200
    assert viewer.get(f"/api/compositions/{row['id']}").status_code == 200
    denied = viewer.post(f"/api/projects/{pid}/compositions",
                         json={"episode_id": stage["episode_id"]})
    assert denied.status_code == 403

    # 外人：列表 404、详情 404，连"存在"都不透露
    outsider = as_role("outsider")
    assert outsider.get(f"/api/projects/{pid}/compositions").status_code == 404
    assert outsider.get(f"/api/compositions/{row['id']}").status_code == 404
    assert editor.get("/api/compositions/999999").status_code == 404


def test_同一个幂等键重放不建第二版(as_role, stage):  # noqa: F811
    _signed(stage)
    pid = stage["project_id"]
    key = f"same-{uuid.uuid4().hex[:8]}"
    body = {"episode_id": stage["episode_id"], "width": 640, "height": 360,
            "idempotency_key": key}
    c = as_role("editor")
    first = c.post(f"/api/projects/{pid}/compositions", json=body)
    again = c.post(f"/api/projects/{pid}/compositions", json=body)
    assert first.status_code == 201 and again.status_code == 201
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["version"] == first.json()["version"]
    assert len(c.get(f"/api/projects/{pid}/compositions").json()) == 1


def test_前置检查不过回422并点名哪几镜(as_role, people, fresh_project, clean_queue):
    from repositories.content import episodes, shots

    pid = fresh_project("editor")
    eid = episodes.create(pid, f"未审集_{uuid.uuid4().hex[:5]}")["id"]
    s1 = shots.create(eid, "已拍未审", "", 1.0, [])["id"]
    s2 = shots.create(eid, "没片", "", 1.0, [])["id"]
    _clip(pid, eid, s1, people["editor"]["id"], "teal")

    r = as_role("editor").post(f"/api/projects/{pid}/compositions",
                               json={"episode_id": eid, "width": 640, "height": 360})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "第 1 镜" in detail and "审核" in detail
    assert "第 2 镜" in detail and "没有成功的视频作业" in detail
    assert s2


# ---------- 字幕入口（阶段 D 的补口） ----------

GOOD_SRT = "1\n00:00:00,000 --> 00:00:01,000\n火\n"


def _upload(client, pid, name, content, mime="text/plain"):
    return client.post(f"/api/projects/{pid}/composition-subtitles",
                       files={"file": (name, content, mime)})


def test_字幕上传列表与删除(as_role, stage):  # noqa: F811
    pid = stage["project_id"]
    c = as_role("editor")

    empty = c.get(f"/api/projects/{pid}/composition-subtitles")
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    # 能力位与文件一起给：界面靠它决定字幕框是可选还是禁用
    assert empty.json()["subtitle_supported"] in (True, False)

    up = _upload(c, pid, "第一版.srt", GOOD_SRT.encode("utf-8"))
    assert up.status_code == 201, up.text
    row = up.json()["items"][0]
    assert row["path"].startswith(f"subtitles/{pid}/")
    assert row["bytes"] == len(GOOD_SRT.encode("utf-8"))
    assert row["name"].endswith(".srt")

    got = _upload(c, pid, "second.vtt", b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhi\n")
    assert got.status_code == 201, got.text
    assert len(got.json()["items"]) == 2

    gone = c.delete(f"/api/projects/{pid}/composition-subtitles"
                    f"?path={quote(row['path'])}")
    assert gone.status_code == 200, gone.text
    assert [i["path"] for i in gone.json()["items"]] == [
        i["path"] for i in got.json()["items"] if i["path"] != row["path"]]


def test_坏字幕在门口就拒(as_role, stage):  # noqa: F811
    pid = stage["project_id"]
    c = as_role("editor")
    cases = [
        ("字幕.txt", GOOD_SRT.encode("utf-8"), "只收"),
        ("空.srt", b"", "空的"),
        ("没轴.srt", "1\n火\n".encode("utf-8"), "时间轴"),
        ("不像vtt.vtt", "1\n00:00:00,000 --> x\n".encode("utf-8"), "WEBVTT"),
        ("超大.srt", ("1\n00:00:00,000 --> 00:00:01,000\n" + "火" * 900_000)
         .encode("utf-8"), "超过"),
        ("不是utf8.srt", b"\xff\xfe\x00bad", "UTF-8"),
    ]
    for name, content, why in cases:
        r = _upload(c, pid, name, content)
        assert r.status_code == 422, (name, r.text)
        assert why in r.json()["detail"], (name, r.json())
    assert c.get(f"/api/projects/{pid}/composition-subtitles").json()["items"] == []


def test_字幕的越权与跨项目边界(as_role, people, fresh_project, stage):  # noqa: F811
    pid = stage["project_id"]
    other = fresh_project("editor")
    c = as_role("editor")
    up = _upload(c, other, "别人的.srt", GOOD_SRT.encode("utf-8"))
    assert up.status_code == 201, up.text
    foreign = up.json()["items"][0]["path"]

    # 看不见的项目：列表 404、上传 404，不透露存在
    outsider = as_role("outsider")
    assert outsider.get(f"/api/projects/{pid}/composition-subtitles").status_code == 404
    assert _upload(outsider, pid, "x.srt", GOOD_SRT.encode("utf-8")).status_code == 404

    # viewer 读得到但删不掉（没有 job:submit）
    project_repo.add_member(pid, people["viewer"]["id"], people["editor"]["id"])
    viewer = as_role("viewer")
    assert viewer.get(f"/api/projects/{pid}/composition-subtitles").status_code == 200
    assert viewer.delete(f"/api/projects/{pid}/composition-subtitles?path=x").status_code == 403

    # 拿别的项目的字幕路径来删：删不动，回 404（不是 403——不承认它在这里可用）
    mine = _upload(c, pid, "我的.srt", GOOD_SRT.encode("utf-8"))
    assert mine.status_code == 201
    cross = c.delete(f"/api/projects/{pid}/composition-subtitles?path={quote(foreign)}")
    assert cross.status_code == 404, cross.text
    assert foreign in [i["path"] for i in
                      c.get(f"/api/projects/{other}/composition-subtitles").json()["items"]]

    # 路径写法本身也不给越界机会
    for sneaky in ["../subtitles/%s/x.srt" % other, "/etc/passwd",
                   "subtitles/%s/../../%s/x.srt" % (pid, other)]:
        r = c.delete(f"/api/projects/{pid}/composition-subtitles?path={quote(sneaky)}")
        assert r.status_code == 404, sneaky


def test_删项目会连字幕一起清掉(as_role, stage):  # noqa: F811
    """字幕不在任何 Job 名下，删项目时不会被"整目录摘作业"顺带带走。

    漏了这一步，`data/jobs/subtitles/<删掉的项目>/` 会永远留在盘上：
    没人看得见它，但每次备份都会多背一份。
    """
    import jobfiles
    import services

    pid = stage["project_id"]
    up = _upload(as_role("editor"), pid, "留下.srt", GOOD_SRT.encode("utf-8"))
    assert up.status_code == 201
    target = jobfiles.subtitle_dir(pid)
    assert target.is_dir() and list(target.iterdir())

    services.delete_project_cascade(pid)
    assert not target.exists()


def test_自动字幕采用成功视频的实际时长(stage):
    from composition import subtitles, validators
    import jobfiles

    first = jobfiles.artifact_at(stage["jobs"][0]["result_paths_json"], 0)
    assert first is not None
    duration = validators.inspect(first)["duration_ms"]
    text = subtitles.build_srt_text(stage["project_id"], stage["episode_id"])
    expected = subtitles._fmt_srt_ts(duration)
    assert f"00:00:00,000 --> {expected}" in text
    assert f"2\n{expected} --> " in text
    path = subtitles.generate_srt_from_shots(stage["project_id"], stage["episode_id"])
    saved = jobfiles.resolve_subtitle(stage["project_id"], path)
    assert saved is not None and saved.read_text() == text


@pytest.mark.parametrize("has_dialogue", [False, True])
def test_未烧录的工程包仅在整集无台词时回退到描述(stage, tmp_path, has_dialogue):
    from zipfile import ZipFile

    from composition import service as composition_service
    from composition.exporter import build_export_bundle_zip
    from repositories.audio import clips

    _signed(stage)
    pid, eid = stage["project_id"], stage["episode_id"]
    if has_dialogue:
        clips.create(project_id=pid, episode_id=eid, shot_id=stage["shot_ids"][1],
                     kind="dialogue", speaker="甲", text="是我。", created_by=stage["user_id"])
    version = composition_service.create(pid, eid, stage["user_id"])
    bundle = tmp_path / "bundle.zip"
    build_export_bundle_zip(version["id"], bundle)
    with ZipFile(bundle) as archive:
        name, = (name for name in archive.namelist() if name.endswith(".srt"))
        text = archive.read(name).decode("utf-8")
    if has_dialogue:
        assert "是我。" in text and "第一镜" not in text and "第二镜" not in text
    else:
        assert "第一镜" in text and "第二镜" in text


def test_导出工程沿用叠化时间码且缺件拦截(stage, tmp_path):
    from composition.exporter import _build_fcpxml, _build_jianying_draft, build_export_bundle_zip
    from composition import service as composition_service
    from repositories.compositions import compositions

    shots = [
        {"seq": 1, "duration_ms": 4000, "transition": "cut", "video": {"path": "missing/v1.mp4"}},
        {"seq": 2, "duration_ms": 4000, "transition": "crossfade", "video": {"path": "missing/v2.mp4"}},
    ]
    draft = _build_jianying_draft("S01E01", shots, [], "", 1280, 720)
    assert draft["duration"] == 7_700_000
    assert draft["tracks"][0]["segments"][1]["target_timerange"]["start"] == 3_700_000
    fcpxml = _build_fcpxml("S01E01", shots, [], 24, 1280, 720)
    assert 'duration="185/24s"' in fcpxml  # round(7.7 * 24) = 185

    comp = compositions.create(
        project_id=stage["project_id"], episode_id=stage["episode_id"],
        pipeline_run_id=None, version=99,
        timeline={"shots": shots, "audio": [], "subtitles": []},
        params={"width": 1280, "height": 720, "fps": 24},
        job_id=None, created_by=None,
    )
    with pytest.raises(composition_service.CompositionInvalid) as exc:
        build_export_bundle_zip(comp["id"], tmp_path / "bundle.zip")
    assert "第 1 镜视频素材缺失" in str(exc.value)
    assert "第 2 镜视频素材缺失" in str(exc.value)


def test_只读回执按项目与提交人查原版(as_role, people, stage, fresh_project):  # noqa: F811
    _signed(stage)
    pid = stage["project_id"]
    url = f"/api/projects/{pid}/compositions"
    c = as_role("editor")
    key = uuid.uuid4().hex
    query = {"request_key": key}
    assert c.get(url, params=query).json() == []
    assert not c.get(url).json()
    body = {"episode_id": stage["episode_id"], "idempotency_key": key}
    first = c.post(url, json=body).json()
    second = c.post(url, json={**body, "idempotency_key": uuid.uuid4().hex}).json()
    assert second["version"] == 2
    receipt, = c.get(url, params=query).json()
    assert receipt["job_id"] == first["job_id"] and receipt["id"] == first["id"]
    assert not receipt["timeline"] and "composition_request_sha256" not in receipt["params"]
    assert c.get(url, params={"request_key": "unknown"}).json() == []
    assert c.get(f"/api/projects/{fresh_project()}/compositions", params=query).json() == []
    project_repo.add_member(pid, people["viewer"]["id"], people["editor"]["id"])
    assert as_role("viewer").get(url, params=query).json() == []
    assert as_role("outsider").get(url, params=query).status_code == 404
    assert len(c.get(url).json()) == 2


def test_原请求复用但换集改混音改字幕不能冒领旧版(as_role, stage):  # noqa: F811
    _signed(stage)
    c = as_role("editor")
    url = f"/api/projects/{stage['project_id']}/compositions"
    body = {"episode_id": stage["episode_id"], "fps": 16, "idempotency_key": uuid.uuid4().hex,
            "audio_gains_db": {"music": -3, "dialogue": 2}}
    first = c.post(url, json=body)
    assert first.status_code == 201
    for change in ({"episode_id": body["episode_id"] + 1}, {"fps": 24}, {"audio_gains_db": {"music": 1}},
                   {"subtitle_path": "other.srt"}, {"bgm_ducking": False}, {"width": 640}):
        assert c.post(url, json={**body, **change}).status_code == 409
    body["audio_gains_db"] = {"dialogue": 2, "music": -3}
    assert c.post(url, json=body).json()["id"] == first.json()["id"]
    assert len(c.get(url).json()) == 1


def test_提交回执初查落后仍复用同一版(stage, monkeypatch):  # noqa: F811
    from composition import service

    _signed(stage)
    ids = (stage["project_id"], stage["episode_id"], stage["user_id"])
    key = uuid.uuid4().hex
    original = service.create(*ids, idempotency_key=key)
    lookup = service.submission_id
    reads = 0

    def delayed(*args, **kwargs):
        nonlocal reads
        reads += 1
        return None if reads == 1 else lookup(*args, **kwargs)

    monkeypatch.setattr(service, "submission_id", delayed)
    assert service.create(*ids, idempotency_key=key)["id"] == original["id"]
    assert len(service.list_for_project(ids[0])) == 1
