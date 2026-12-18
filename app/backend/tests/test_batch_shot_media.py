"""按文件名批量匹配视频。重排防护、内容复用和事务竞态均走真实上传接口。"""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

import jobfiles
from config import FFMPEG_BIN
from db import in_transaction
from repositories.content import assets, episodes, shots
from repositories.jobs import jobs
from repositories.projects import projects
from repositories.users import users
from services.jobs_pkg import media_import
from test_m3_features import _write_test_png
from test_shot_media import _upload, has_media
from test_shots import _asset, _episode, _shot

pytestmark = has_media


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("batch")
    videos = []
    for color in ("red", "green"):
        path = folder / f"{color}.mp4"
        subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                        f"color=c={color}:s=160x90:d=0.2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(path)], check=True)
        videos.append(path.read_bytes())
    return videos


@pytest.fixture
def shared_episode(fresh_project, as_role):
    pid, eid = _episode(fresh_project)
    collaborator = as_role.id("outsider")
    projects.add_member(pid, collaborator, as_role.id("editor"))
    try:
        yield pid, eid
    finally:
        projects.remove_member(pid, collaborator)


def _batch(c, sid, eid, payload, key="first", name="E01_S01.mp4", **fields):
    data = {"expected_revision": 1, "expected_seq": 1, "expected_episode_id": eid,
            "expected_episode_seq": 1, "request_key": key, **fields}
    return c.post(f"/api/shots/{sid}/media", data={k: v for k, v in data.items() if v is not None},
                  files={"file": (name, payload, "video/mp4")})


def test_batch_guards(as_role, fresh_project, clips, tmp_path):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    assert _batch(as_role("outsider"), sid, eid, clips[0]).status_code == 404
    assert _batch(as_role("viewer"), sid, eid, clips[0]).status_code == 403
    for field in ("expected_seq", "expected_episode_id", "expected_episode_seq"):
        for invalid in (None, 0):
            assert _batch(c, sid, eid, clips[0], **{field: invalid}).status_code == 422
        assert _batch(c, sid, eid, clips[0], **{field: 99999}).status_code == 409
    assert _batch(c, sid, eid, clips[0], expected_revision=2).status_code == 409
    png = _write_test_png(tmp_path / "fake.png").read_bytes()
    assert _batch(c, sid, eid, png).status_code == 422
    assert not jobs.ids_for_project(pid)


@pytest.mark.parametrize("change", ["episode", "shot", "revision", "asset", "permission", "role"])
def test_recheck_inside_transaction(as_role, shared_episode, clips, monkeypatch, change):
    pid, eid = shared_episode
    c = as_role("editor")
    aid = _asset(c, pid, "女主角")
    sid = _shot(c, eid, asset_ids=[aid])["id"]
    other = _shot(c, eid)["id"]
    next_eid = episodes.create(pid, "第二集")["id"]
    original = media_import._validate
    uid = as_role.id("outsider")
    roles = users.roles_for(uid)

    def during_decode(path, ext):
        assert not in_transaction()
        if change == "episode":
            episodes.reorder(pid, [next_eid, eid])
        elif change == "shot":
            shots.reorder(eid, [other, sid])
        elif change == "revision":
            assert c.patch(f"/api/shots/{sid}", json={"expected_revision": 1, "summary": "换景"}).is_success
        elif change == "asset":
            assets.update(aid, project_id=pid, kind="character", name="女主角", summary="",
                          consistency_prompt="换装", aliases=[], tags=[])
        elif change == "role":
            users.set_roles(uid, ["viewer"])
        else:
            projects.remove_member(pid, uid)
        return original(path, ext)

    monkeypatch.setattr(media_import, "_validate", during_decode)
    try:
        response = _batch(as_role("outsider"), sid, eid, clips[0])
    finally:
        if change == "role":
            users.set_roles(uid, roles)
    assert response.status_code == {"permission": 404, "role": 403}.get(change, 409), response.text
    assert shots.get(sid)["revision"] == (2 if change == "revision" else 1)
    assert not jobs.ids_for_project(pid)


def test_batch_reuses_content_only_within_user_shot_source(as_role, shared_episode, clips):
    pid, eid = shared_episode
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    other = _shot(c, eid)["id"]
    single = _upload(c, sid, clips[0], key="first").json()
    first = _batch(c, sid, eid, clips[0]).json()
    assert first["job_id"] != single["job_id"] and not first["reused"]
    for key in ("first", "again", None):
        assert _batch(c, sid, eid, clips[0], key, "重命名.mp4").json() == {**first, "reused": True}
    stored = jobs.get(first["job_id"])
    assert json.loads(stored["params_json"])["filename"] == "E01_S01.mp4"
    assert _batch(c, sid, eid, clips[1]).status_code == 409
    assert not _batch(c, sid, eid, clips[1], key=None).json()["reused"]
    assert _batch(c, sid, eid, clips[1], key=None).json()["reused"]
    assert _batch(c, sid, eid, clips[1]).status_code == 409
    assert not _batch(c, other, eid, clips[0], expected_seq=2).json()["reused"]
    assert not _batch(as_role("outsider"), sid, eid, clips[0]).json()["reused"]
    assert c.patch(f"/api/shots/{sid}", json={"expected_revision": 1, "summary": "换景"}).status_code == 200
    assert _batch(c, sid, eid, clips[0]).status_code == 409
    assert not _batch(c, sid, eid, clips[0], key="new", expected_revision=2).json()["reused"]
    assert len(jobs.ids_for_project(pid)) == 6


def test_batch_verifies_stored_bytes(as_role, fresh_project, clips):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    first = _batch(c, sid, eid, clips[0]).json()
    path = jobfiles.artifact_at(jobs.get(first["job_id"])["result_paths_json"], 0)
    try:
        path.write_bytes(b"x" * len(clips[0]))
        assert _batch(c, sid, eid, clips[0], key="other").status_code == 409
        path.unlink()
        missing = _batch(c, sid, eid, clips[0])
        assert missing.status_code == 409 and "单镜" in missing.text
    finally:
        path.write_bytes(clips[0])
    assert len(jobs.ids_for_project(pid)) == 1


def test_batch_simultaneous_retries(as_role, fresh_project, clips, monkeypatch):
    pid, eid = _episode(fresh_project)
    sid = _shot(as_role("editor"), eid)["id"]
    barrier = Barrier(2, timeout=10)
    original = media_import._validate

    def simultaneous(path, ext):
        info = original(path, ext)
        barrier.wait()
        return info

    monkeypatch.setattr(media_import, "_validate", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_batch, as_role("editor"), sid, eid, clips[0], key) for key in ("a", "b")]
        results = [future.result().json() for future in futures]
    assert results[0]["job_id"] == results[1]["job_id"]
    assert sorted(item["reused"] for item in results) == [False, True]
    assert len(jobs.ids_for_project(pid)) == 1
