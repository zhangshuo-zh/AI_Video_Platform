"""分镜局部编辑、工作台截帧与并发写保护。"""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import jobfiles
import services
from config import FFMPEG_BIN, FILES_DIR
from db import get_conn, in_transaction
from repositories.content import shots
from repositories.jobs import jobs
from services import content_operations
from test_m3_features import _has_ffmpeg, _make_approved_video
from test_shots import _asset, _episode, _put, _shot


def test_patch_preserves_omissions_allows_clear_and_guards_put(as_role, fresh_project):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    asset_id = _asset(c, pid, "夜巡人")
    shot = _shot(c, eid, asset_ids=[asset_id], prompt="月光", style="水墨", trim_out_ms=500,
                 first_frame_image="first.png", last_frame_image="last.png",
                 reference_requirements=[{"asset_id": asset_id, "purpose": "正面"}])
    # 直接导入的旧镜头可能保留首尾空白，改提示词不能顺手重新排版其他字段。
    with get_conn() as conn:
        conn.execute("UPDATE shot SET summary = ?, style = ? WHERE id = ?",
                     ("  转入室内\n", "  水墨  ", shot["id"]))
    shot = c.get(f"/api/episodes/{eid}/shots").json()[0]
    path = f"/api/shots/{shot['id']}"
    changed = c.patch(path, json={"expected_revision": 1, "prompt": " 风声 "})
    assert changed.status_code == 200, changed.text
    assert shot["revision"] == 1
    assert changed.json() == {**shot, "prompt": "风声", "revision": 2}
    assert c.patch(path, json={"expected_revision": 1, "style": "写实"}).status_code == 409
    assert _put(c, shot["id"], expected_revision=1).status_code == 409
    assert c.get(f"/api/episodes/{eid}/shots").json() == [changed.json()]
    assert c.get(f"{path}/workbench").json()["setting"]["revision"] == 2

    empty = c.patch(path, json={"expected_revision": 2, "asset_ids": [], "prompt": "",
                                "trim_out_ms": 0, "first_frame_image": ""})
    assert empty.status_code == 200, empty.text
    assert empty.json() == {**shot, "asset_ids": [], "reference_requirements": [], "prompt": "",
                            "trim_out_ms": 0, "first_frame_image": "", "revision": 3}
    assert _put(c, shot["id"], expected_revision=3).json()["revision"] == 4
    assert _put(c, shot["id"]).json()["revision"] == 5


def test_patch_revalidates_merged_trim_whitelist_and_references(as_role, fresh_project):
    _, eid = _episode(fresh_project)
    c = as_role("editor")
    other = _asset(c, fresh_project("editor"), "其他项目角色")
    shot = _shot(c, eid, trim_in_ms=200, trim_out_ms=1000)
    path = f"/api/shots/{shot['id']}"
    for bad in ({}, {"prompt": None}, {"summary": "  "}, {"summary": None},
                {"reference_requirements": None}, {"trim_in_ms": 1000}, {"trim_out_ms": 150},
                {"asset_ids": [other]}, {"reference_requirements": [{"asset_id": other, "purpose": "正面"}]},
                {"seq": 3}, {"episode_id": 99}, {"revision": 99}, {"source_stale": True}):
        response = c.patch(path, json={"expected_revision": 1, **bad})
        assert response.status_code == 422, (bad, response.text)
    assert c.patch(path, json={"prompt": "无版本"}).status_code == 422
    assert c.get(f"/api/episodes/{eid}/shots").json() == [shot]
    assert c.patch(path, json={"expected_revision": 1, "trim_in_ms": 300}).status_code == 200


@pytest.fixture
def frame_scene(as_role, fresh_project, people, clean_queue):
    if not _has_ffmpeg():
        pytest.skip("本机没有 ffmpeg")
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    first, second, third = [_shot(c, eid)["id"] for _ in range(3)]
    job = _make_approved_video(pid, eid, first, people["editor"]["id"], "red", second_color="blue")
    return c, pid, eid, first, second, third, job


def test_workbench_index_follows_reorder_and_limits_fields(frame_scene):
    c, _, eid, first, second, third, _ = frame_scene
    order = [second, first, third]
    assert c.put(f"/api/episodes/{eid}/shots/reorder", json={"shot_ids": order}).status_code == 200
    wb = c.get(f"/api/shots/{first}/workbench").json()
    assert [row["id"] for row in wb["shot_index"]] == order
    assert all(set(row) == {"id", "seq", "summary"} for row in wb["shot_index"])
    assert wb["next_shot_id"] == third


def test_extract_binds_job_artifact_and_both_shot_revisions(frame_scene, people):
    c, pid, eid, first, second, third, job = frame_scene
    path = f"/api/shots/{first}"
    newer = _make_approved_video(pid, eid, first, people["editor"]["id"], "green")
    # 同一作业含多件视频产物，选中第 2 件；作业、产物下标任一丢失都会拿到绿色。
    paths = json.loads(newer["result_paths_json"]) + json.loads(job["result_paths_json"])
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json = ? WHERE id = ?", (json.dumps(paths), job["id"]))
    wb = c.get(f"{path}/workbench").json()
    selected = next(item for item in wb["videos"]["jobs"] if item["job_id"] == job["id"])
    assert selected["artifact_version"] == services.artifact_version(jobs.get(job["id"]))
    assert wb["next_shot_id"] == second and wb["next_shot_revision"] == 1
    assert wb["next_shot_first_frame_image"] == ""
    opts = {"job_id": job["id"], "artifact_index": 1, "expected_artifact_version": selected["artifact_version"],
            "expected_revision": wb["setting"]["revision"], "expected_next_shot_id": second,
            "expected_next_revision": 1, "apply_to_next_shot": True, "apply_to_self_last_frame": True}
    for bad in ({"expected_revision": 2}, {"expected_next_revision": 2}, {"expected_next_shot_id": third},
                {"expected_artifact_version": "0" * 16}):
        assert c.post(f"{path}/extract-frame", json={**opts, **bad}).status_code == 409
    assert c.post(f"{path}/extract-frame", json={**opts, "artifact_index": 2}).status_code == 422
    response = c.post(f"{path}/extract-frame", json=opts)
    assert response.status_code == 200, response.text
    image = response.json()["frame_path"]
    red, green, blue = subprocess.run([
        FFMPEG_BIN, "-v", "error", "-i", str(FILES_DIR / image),
        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], check=True, capture_output=True).stdout
    assert red < 30 and green < 30 and blue > 200
    assert shots.get(first)["last_frame_image"] == shots.get(second)["first_frame_image"] == image
    assert shots.get(first)["revision"] == shots.get(second)["revision"] == 2
    assert _put(c, second, expected_revision=1).status_code == 409
    wb = c.get(f"{path}/workbench").json()
    assert wb["next_shot_revision"] == 2 and wb["next_shot_first_frame_image"] == image
    last = c.get(f"/api/shots/{third}/workbench").json()
    assert last["next_shot_revision"] is None and last["next_shot_first_frame_image"] is None


@pytest.mark.parametrize("change", ["reorder", "slot", "manifest", "fail"])
def test_extract_rechecks_after_ffmpeg_and_cleans_incomplete_png(frame_scene, monkeypatch, change):
    c, pid, eid, first, second, third, job = frame_scene
    calls = []
    real_run = subprocess.run

    def grab(argv, **kwargs):
        if "-frames:v" not in argv:
            return real_run(argv, **kwargs)
        assert not in_transaction()
        calls.append(argv)
        Path(argv[-1]).write_bytes(b"partial")
        if change == "reorder":
            shots.reorder(eid, [first, third, second])
        elif change == "slot":
            shots.set_frame_image(second, first_frame_image="changed.png")
        elif change == "manifest":
            with get_conn() as conn:
                conn.execute("UPDATE job SET result_paths_json = '[]' WHERE id = ?", (job["id"],))
        return SimpleNamespace(returncode=int(change == "fail"))

    monkeypatch.setattr(content_operations.subprocess, "run", grab)
    # 兼容请求未带 revision，仍须以截帧前的目标镜和槽位为准。
    response = c.post(f"/api/shots/{first}/extract-frame",
                      json={"job_id": job["id"], "apply_to_self_last_frame": True})
    assert response.status_code == (422 if change == "fail" else 409), response.text
    assert len(calls) == 1 and not Path(calls[0][-1]).exists()
    assert shots.get(first)["last_frame_image"] == shots.get(third)["first_frame_image"] == ""
    assert shots.get(second)["first_frame_image"] == ("changed.png" if change == "slot" else "")
    assert shots.get(second)["revision"] == (2 if change == "slot" else 1)


def test_legacy_put_cannot_erase_new_frame_and_revision_is_not_source_version(as_role, fresh_project):
    _, eid = _episode(fresh_project)
    c = as_role("editor")
    shot = _shot(c, eid)
    sid = shot["id"]
    original = services.shot_source_version(shots.get(sid))
    shots.set_frame_image(sid, last_frame_image="tail.png")
    assert services.shot_source_version(shots.get(sid)) == original
    assert _put(c, sid, last_frame_image="").status_code == 409
    assert _put(c, sid, last_frame_image="other.png").status_code == 409
    assert _put(c, sid).json()["last_frame_image"] == "tail.png"
    assert _put(c, sid, expected_revision=3, last_frame_image="").json()["last_frame_image"] == ""


def test_extract_rejects_past_end_and_handles_player_at_end(frame_scene):
    c, _, _, first, second, _, job = frame_scene
    endpoint = f"/api/shots/{first}/extract-frame"
    target = jobfiles.artifact_at(job["result_paths_json"], 0)
    duration = content_operations.validators.inspect(target)["duration_ms"]
    opts = {"job_id": job["id"], "apply_to_next_shot": False}
    assert c.post(endpoint, json={**opts, "offset_ms": duration + 1}).status_code == 422
    for offset in (duration, duration - 1):
        response = c.post(endpoint, json={**opts, "offset_ms": offset})
        assert response.status_code == 200, response.text
        assert (FILES_DIR / response.json()["frame_path"]).is_file()
    assert shots.get(first)["revision"] == shots.get(second)["revision"] == 1


def test_extract_rolls_back_first_write_when_second_fails(frame_scene, monkeypatch):
    c, pid, _, first, second, _, job = frame_scene
    original = shots.set_frame_image

    def fail_self(sid, **kwargs):
        if sid == first:
            assert shots.get(second)["first_frame_image"]
            return None
        return original(sid, **kwargs)

    monkeypatch.setattr(shots, "set_frame_image", fail_self)
    response = c.post(f"/api/shots/{first}/extract-frame",
                      json={"job_id": job["id"], "apply_to_self_last_frame": True})
    assert response.status_code == 409
    assert shots.get(second)["first_frame_image"] == ""
    assert shots.get(second)["revision"] == 1
    assert not list((FILES_DIR / "shots" / str(pid)).glob("*.png"))


def test_workbench_rail_frames_scoped_to_episode_and_doc_read(as_role, fresh_project, monkeypatch):
    import deps
    from repositories.content import episodes

    pid, eid = _episode(fresh_project)
    editor = as_role("editor")
    first = _shot(editor, eid)["id"]
    path = f"/api/shots/{first}/workbench"
    assert editor.get(path).json()["shot_frame_refs"] == {}
    _shot(editor, eid)
    third = _shot(editor, eid, first_frame_image="/files/shots/13/thumb.png", summary="长" * 65)["id"]
    fourth = _shot(editor, eid, first_frame_image="24/candidate.png")["id"]
    _shot(editor, eid, first_frame_image="https://example.invalid/outside.png")
    _shot(editor, eid, first_frame_image="shots/2/../unsafe.png")
    other = episodes.create(pid, "另一集")["id"]
    _shot(editor, other, first_frame_image="shots/91/other.png")
    workbench = editor.get(path).json()
    assert workbench["shot_frame_refs"] == {str(third): "shots/13/thumb.png", str(fourth): "24/candidate.png"}
    assert all(set(item) == {"id", "seq", "summary"} for item in workbench["shot_index"])
    assert workbench["shot_index"][2]["summary"] == "长" * 48
    assert as_role("outsider").get(path).status_code == 404
    original = deps.users.permissions_for
    monkeypatch.setattr(deps.users, "permissions_for", lambda user: original(user) - {"doc:read"})
    restricted = editor.get(path)
    assert restricted.status_code == 200
    assert restricted.json()["shot_frame_refs"] == {}
    assert "thumb.png" not in restricted.text and "candidate.png" not in restricted.text


def test_workbench_rail_frames_only_for_short_episodes():
    from production_pkg.workbench import _rail_frames

    rows = [{"id": i, "first_frame_image": f"shots/{i}/thumb.png"} for i in range(1, 98)]
    assert len(_rail_frames(rows[:96])) == 96
    assert _rail_frames(rows) == {}
