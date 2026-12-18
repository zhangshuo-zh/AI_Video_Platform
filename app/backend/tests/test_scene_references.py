"""场景参考只动明选的镜头，来源与搭配版本任一失效时整批回滚。"""

import pytest

from config import FILES_DIR
from repositories.content import shots as shot_repo
from repositories.jobs import jobs
from services.scene_references import scene_reference_catalog


@pytest.fixture
def scene(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "海岸"}).json()["id"]
    ep = f"/api/episodes/{eid}"
    shots = [c.post(ep + "/shots", json={"summary": title, "prompt": "原提示"}).json()
             for title in ("远眺", "回眸")]
    aid = c.post(f"/api/projects/{pid}/assets", json={"kind": "character", "name": "岑听澜"}).json()["id"]
    url = ep + "/scene-references"
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                        "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")
    for name in ("披肩", "常服"):
        vid = c.post(f"/api/assets/{aid}/variants", json={"variant_type": "outfit", "name": name}).json()["id"]
        path = c.post(f"/api/asset-variants/{vid}/images",
                      files={"file": ("ref.png", png, "image/png")}).json()["ref_images"][0]
        assert c.put(f"/api/assets/{aid}/image-purpose", json={
            "path": path, "variant_id": vid, "purpose": "侧面",
        }).status_code == 204
    first, last = c.get(url, params={"asset_id": aid}).json()["images"]
    assert first["label"] != last["label"] and first["purpose"] == last["purpose"] == "侧面"
    body = {"name": "海风", "first": first, "last": last, "model_key": "mlx-video/wan2.2-i2v-a14b",
            "targets": [{"shot_id": s["id"], "expected_revision": s["revision"]} for s in shots]}
    return c, pid, eid, ep, url, body


def test_lock_selectively_update_and_keep_receipts(scene, clean_queue):
    c, pid, eid, ep, url, body = scene
    original = body["first"]
    aid, path = original["asset_id"], original["path"]
    sid = body["targets"][0]["shot_id"]
    initial = c.post(url, json=body)
    assert initial.status_code == 200, initial.text
    shots = c.get(ep + "/shots").json()
    assert all(s["first_frame_image"] == path and s["asset_ids"] == [aid] for s in shots)
    assert shots[0]["variant_ids"] == [original["variant_id"], body["last"]["variant_id"]]
    row = jobs.create({"project_id": pid, "episode_id": eid, "shot_id": sid, "capability": "video",
                       "kind": "video_local", "execution_mode": "local", "provider_code": "mlx-video",
                       "model_code": "wan2.2-i2v-a14b", "params": {"image": path}, "input_refs": [original]})
    jid = row["id"]
    assert c.get(url, params={"asset_id": aid}).json()["receipts"] == []
    assert jobs.claim_next("scene", 60)["id"] == jid
    jobs.succeed(jid, "scene", "", [], 1, resources={"runner": "mlx-video", "image": str(FILES_DIR.resolve() / path)})
    old = dict(jobs.get(jid))
    assert c.get(url, params={"asset_id": aid}).json()["receipts"] == [
        {"job_id": jid, "seq": 1, "path": path, "field": "first_frame_image"}]
    assert scene_reference_catalog(eid, pid, aid, False)["receipts"] is None
    update = {**body, "first": body["last"], "last": None, "expected_version": initial.json()["version"],
              "targets": [{"shot_id": sid, "expected_revision": shots[0]["revision"]}]}
    assert c.post(url, json=update).status_code == 200
    changed, untouched = c.get(ep + "/shots").json()
    assert changed["first_frame_image"] == body["last"]["path"]
    assert changed["last_frame_image"] == shots[0]["last_frame_image"]
    assert changed["prompt"] == "原提示" and untouched == shots[1]
    assert dict(jobs.get(jid)) == old
    update["targets"][0]["expected_revision"] = changed["revision"]
    assert c.post(url, json=update).status_code == 409
    assert c.get(url).json()["presets"][0]["first"] == body["last"]


def test_atomic_rollback_for_stale_target_wrong_scope_and_disabled(scene, fresh_project, monkeypatch):
    c, pid, eid, ep, url, body = scene
    before = c.get(ep + "/shots").json()
    other = c.post(f"/api/projects/{pid}/episodes", json={"title": "别集"}).json()["id"]
    foreign = c.post(f"/api/episodes/{other}/shots", json={"summary": "切换"}).json()
    a, b = body["targets"]
    for target, status in ((a, 422), ({**b, "expected_revision": 999}, 409), ({**b, "shot_id": foreign["id"]}, 404)):
        assert c.post(url, json={**body, "targets": [a, target]}).status_code == status
        assert c.get(ep + "/shots").json() == before and not c.get(url).json()["presets"]
    foreign_pid = fresh_project("editor")
    aid = c.post(f"/api/projects/{foreign_pid}/assets", json={"kind": "character", "name": "岑听澜"}).json()["id"]
    assert c.get(url, params={"asset_id": aid}).status_code == 404
    assert c.post(url, json={**body, "first": {**body["first"], "asset_id": aid}}).status_code == 404
    assert c.post(ep + "/asset-presets", json={"name": "海风", "asset_ids": [body["first"]["asset_id"]]}).is_success
    assert c.post(url, json=body).status_code == 409
    monkeypatch.setenv("FASTVIDEO_PILOT_SCENE_REFS", "0")
    assert c.get(url).status_code == c.post(url, json=body).status_code == 404
    assert c.get(ep + "/asset-presets").json()[0]["name"] == "海风"


def test_limits_and_stale_image(scene):
    c, _, _, ep, url, body = scene
    models = {m["key"]: m["limit"] for m in c.get(url).json()["models"]}
    text = "mlx-video/wan2.2-t2v-a14b"
    assert models[body["model_key"]] == 2 and models[text] == 0
    assert c.post(url, json={**body, "model_key": text}).status_code == 422
    assert c.post(url, json={**body, "extra_frame": body["last"]}).status_code == 422
    ref = body["first"]
    assert c.post(url, json={**body, "first": {**ref, "variant_id": body["last"]["variant_id"]}}).status_code == 409
    assert c.post(url, json={**body, "first": {**ref, "purpose": "错误"}}).status_code == 409
    file = FILES_DIR / ref["path"]
    file.write_bytes(b"changed")
    assert c.post(url, json=body).status_code == 409
    file.unlink()
    assert c.post(url, json=body).status_code == 409
    assert not c.get(url, params={"asset_id": ref["asset_id"]}).json()["images"][0]["sha256"]
    assert all(not s["first_frame_image"] for s in c.get(ep + "/shots").json())


def test_removing_source_does_not_retarget_locked_shots(scene, monkeypatch):
    c, _, _, ep, url, body = scene
    saved = c.post(url, json=body)
    assert saved.status_code == 200
    ref = body["first"]
    shot_repo.set_frame_image(body["targets"][0]["shot_id"], first_frame_image=f"/files/{ref['path']}",
                              last_frame_image="")
    original = c.get(ep + "/shots").json()
    assert c.get(url).json()["presets"][0]["related_shot_ids"] == [s["id"] for s in original]
    old_path = FILES_DIR / ref["path"]
    old_content = old_path.read_bytes()
    delete = c.delete(f"/api/asset-variants/{ref['variant_id']}/images", params={"path": ref["path"]})
    assert delete.is_success, delete.text
    assert old_path.read_bytes() == old_content
    assert c.get(url).json()["presets"][0]["first"] == ref
    target = {"shot_id": original[0]["id"], "expected_revision": original[0]["revision"]}
    assert c.post(url, json={**body, "expected_version": saved.json()["version"], "targets": [target]}).status_code == 409
    monkeypatch.setenv("FASTVIDEO_PILOT_SCENE_REFS", "0")
    assert c.get(url).status_code == 404
    assert c.get(ep + "/shots").json() == original
    assert c.get(ep + "/asset-presets").json()[0]["asset_ids"] == [ref["asset_id"]]
