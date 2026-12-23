"""第十四批。隔离库、真实 FFmpeg、真实工作流编译，不调用外部服务。"""
import json
import subprocess

import pytest

import jobfiles
from composition.validators import inspect
from config import FILES_DIR, FFMPEG_BIN
from db import get_conn
from repositories.content import shots
from repositories.jobs import jobs
from runners_pkg.comfyui_workflow import _comfyui_workflow_payload
from services.artifact_state import artifact_version
from test_composition import _approve, _clip, _has_ffmpeg
from test_episode_cut import _save
from test_shot_workflows import preview, sample  # noqa: F401 (pytest fixture)

MEDIA = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


def board(sample, style="cg"):
    c, _, shot, url, paths = sample
    for i, path in enumerate(paths):
        (FILES_DIR / path).write_bytes(f"frame-{i}".encode())
    links = c.get(url).json()["images"]
    refs = [next(k for k, v in links.items() if k.startswith("ref-") and v["path"] == path) for path in paths[2:]]
    data = dict(style=style, revision=shot["revision"], version=0,
                slots=dict(hang="first", grip=refs[0], free=refs[1], hold="last"))
    r = c.put(url + "/flute", json=data)
    assert r.status_code == 200, r.text
    return data, r.json()


@pytest.mark.parametrize("style", ["cg", "film", "cel", "ink"])
def test_four_states_reach_renderer_graph(sample, style):
    c, pid, shot, url, paths = sample
    body, saved = board(sample, style)
    assert c.put(url + "/flute", json=body).status_code == 409
    assert c.get(url + "/flute?style=" + ("cg" if style == "ink" else "ink")).json()["slots"] == {}
    assert saved["version"] == 1 and len(saved["stages"]) == 8
    assert list(saved["names"].values()) == ["悬挂", "握住", "离扣", "横持"]
    order = [paths[0], paths[2], paths[3], paths[1]]
    for i, stage in enumerate(saved["stages"]):
        r = preview(sample, stage, style, board_version=1)
        assert r.status_code == 200, r.text
        args = r.json()
        p = args["params"]
        assert p["seed"] == 121104 and "红穗" in args["prompt"] and "人物占比" in args["prompt"]
        if i >= 4:
            assert p["image"] == order[(i-4) % 3]
            assert p.get("last_frame_image") == (None if style == "film" else order[min(i-3, 3)])
            assert p["frames"] == p["fps"] * (1 if i < 7 else 3) + 1
            if style != "film":
                assert "sliding grip" in p["negative_prompt"]
        graph = _comfyui_workflow_payload(args["prompt"], p, init_filename="ref.png", video=i >= 4)
        assert sum(n["class_type"] == "LoadImage" for n in graph.values()) == (2 if i >= 4 and style != "film" else 1)
    assert not jobs.ids_for_project(pid)
    assert c.post(f"/api/projects/{pid}/shot-workflows", json=dict(name="笛",
        definition=dict(style=style, stages=saved["stages"]))).status_code == 201


def test_fail_closed_for_duplicate_foreign_removed_and_changed_refs(sample):
    c, _, shot, url, paths = sample
    data, saved = board(sample)
    for ref in ["../xx.png", "first", "ref-" + "0"*24]:
        assert c.put(url + "/flute", json={**data, "version": 1,
            "slots": {**data["slots"], "grip": ref}}).status_code == 422
    stage = saved["stages"][4]
    assert preview(sample, stage, board_version=0).status_code == 422
    (FILES_DIR / paths[2]).write_bytes(b"changed")
    assert preview(sample, stage, board_version=1).status_code == 422
    assert c.get(url + "/flute?style=cg").json()["invalid"] == ["grip"]
    assert c.put(url + "/flute", json={**data, "version": 1}).status_code == 409
    assert shots.get(shot["id"])["revision"] == shot["revision"]


@MEDIA
def test_capture_uses_previous_trim_invalidates_without_overwriting(sample, as_role, clean_queue):
    c, pid, prev, _, paths = sample
    eid, uid = prev["episode_id"], as_role.id("editor")
    current = shots.create(eid, "取笛", "取笛", 3, [], first_frame_image=paths[0])
    job = _clip(pid, eid, prev["id"], uid, "blue")
    url = f"/api/shots/{current['id']}/workflows/flute"
    assert c.get(url + "?style=cg").json()["previous"] is None
    _approve(job, pid, uid)
    assert _save(c, prev["id"], job, trim_out_ms=750).status_code == 200
    prior = c.get(url + "?style=cg").json()["previous"]
    assert prior["out_ms"] == 750
    data = dict(capture=True, previous=prior, slots={}, style="cg", version=0, revision=current["revision"])
    r = c.put(url, json=data)
    assert r.status_code == 200, r.text
    assert (FILES_DIR / r.json()["images"]["flute_hang"]["path"]).read_bytes().startswith(b"\x89PNG")
    assert shots.get(current["id"])["first_frame_image"] == paths[0]
    assert _save(c, prev["id"], job, trim_out_ms=600).status_code == 200
    assert c.get(url + "?style=cg").json()["invalid"] == ["hang"]
    assert c.put(url, json={**data, "version": 1}).status_code == 409


@MEDIA
def test_history_restores_binding_and_trim_with_rechecks(sample, as_role, clean_queue):
    from composition.timeline import build

    c, pid, sh, _, _ = sample
    sid, eid, uid = sh["id"], sh["episode_id"], as_role.id("editor")
    a, b = [_clip(pid, eid, sid, uid, color) for color in ("red", "blue")]
    for job in (a, b):
        _approve(job, pid, uid)
    assert _save(c, sid, a, trim_in_ms=100, trim_out_ms=750).status_code == 200
    result = _save(c, sid, b, trim_in_ms=50, trim_out_ms=600).json()
    version = result["history"][0]["id"]

    def restore(shot_id, rev):
        return c.post(f"/api/shots/{shot_id}/cut/history/{version}/restore", json=dict(expected_revision=rev))

    other = shots.create(eid, "另一镜", "", 3, [])
    assert restore(other["id"], other["revision"]).status_code == 404
    shots.delete(other["id"])
    assert restore(sid, sh["revision"]).status_code == 409
    restored = restore(sid, result["revision"])
    assert restored.status_code == 200, restored.text
    assert restored.json()["adopted"]["job_id"] == a["id"]
    assert restored.json()["history"][0]["selection"]["job_id"] == b["id"]
    assert (restored.json()["trim_in_ms"], restored.json()["trim_out_ms"]) == (100, 750)
    assert build(pid, eid)["shots"][0]["video"]["job_id"] == a["id"]
    out = _save(c, sid, b).json()
    jobfiles.artifact_at(a["result_paths_json"], 0).write_bytes(b"xx")
    assert restore(sid, out["revision"]).status_code in (409, 422)
    assert jobs.working_videos(eid)[sid]["id"] == b["id"]


@MEDIA
@pytest.mark.parametrize("style,fps", [("cg", 16), ("film", 24)])
def test_real_join_bounds_audio_and_isolation(sample, as_role, clean_queue, style, fps):
    c, pid, sh, url, _ = sample
    _, saved = board(sample, style)
    uid = as_role.id("editor")
    picks = []
    for index, color in enumerate(["red", "green", "blue"]):
        p = preview(sample, saved["stages"][4+index], style, board_version=1).json()["params"]
        job = _clip(pid, sh["episode_id"], sh["id"], uid, color)
        path = jobfiles.artifact_at(job["result_paths_json"], 0)
        audio = ["-f", "lavfi", "-i", "sine=frequency=330:duration=1.04", "-c:a", "aac"] if fps == 24 else []
        subprocess.run([FFMPEG_BIN, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={color}:s=640x480:r={fps}:d=1.03", *audio,
                        "-frames:v", str(fps+1), "-c:v", "libx264", str(path)], check=True)
        with get_conn() as conn:
            conn.execute("UPDATE job SET provider_code='comfyui',params_json=? WHERE id=?",
                         (json.dumps(p), job["id"]))
        picks.append(dict(job_id=job["id"], artifact_version=artifact_version(job)))
    data = dict(style=style, revision=sh["revision"], version=1, segments=picks)
    link = url + "/flute/assemble"
    assert c.post(link, json={**data, "segments": picks[::-1]}).status_code == 422
    assert c.post(link, json={**data, "version": 2}).status_code == 409
    result = c.post(link, json=data)
    assert result.status_code == 200, result.text
    jid = result.json()["job_id"]
    assert c.post(link, json=data).json()["job_id"] == jid
    job = jobs.get(jid)
    got = inspect(jobfiles.artifact_at(job["result_paths_json"], 0), timings=True)
    assert (got["frames"], got["has_audio"]) == (3*fps+1, fps == 24)
    assert not shots.get(sh["id"])["adopted_video_json"]
    assert not c.get(f"/api/shots/{sh['id']}/workbench").json()["preview"]["formal_video"]
