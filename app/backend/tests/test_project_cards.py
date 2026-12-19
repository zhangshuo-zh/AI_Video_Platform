"""项目中心的候选边界、版本冲突和多集状态必须与制作页一致。"""
from PIL import Image

import config
from db import get_conn
from repositories.content import assets, episodes
from repositories.jobs import jobs


def _media(pid, name="旧船"):
    aid = assets.create(pid, "scene", name, "", "", [])["id"]
    ref = f"{aid}/pier.png"
    path = config.FILES_DIR / ref
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 20), "#204850").save(path)
    assets.add_image(aid, ref)
    return ref


def _cover(client, pid):
    items = client.get("/api/projects?include_covers=true").json()
    return next(p["cover"] for p in items if p["id"] == pid)


def test_cover_auto_select_pin_conflict_and_missing(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    url = f"/api/projects/{pid}/cover"
    assert _cover(c, pid)["path"] == ""
    ref = _media(pid)
    eid = episodes.create(pid, "开场")["id"]
    frame = f"shots/{pid}/wide.png"
    path = config.FILES_DIR / frame
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 22)).save(path)
    response = c.post(f"/api/episodes/{eid}/shots", json={
        "summary": "远景", "prompt": "江面", "duration": 3, "asset_ids": [], "first_frame_image": frame})
    assert response.status_code == 201, response.text
    assert _cover(c, pid)["path"] == frame
    assert [r["path"] for r in c.get(url + "s").json()] == [frame, ref]
    request = {"path": ref, "expected_revision": 0}
    assert c.put(url, json=request).status_code == 204
    assert c.put(url, json=request).status_code == 409
    pinned = _cover(c, pid)
    assert pinned["pinned"] and pinned["path"] == ref and pinned["revision"] == 1
    (config.FILES_DIR / ref).write_bytes(b"not an image")
    assert _cover(c, pid)["missing"] and _cover(c, pid)["path"] == frame
    (config.FILES_DIR / ref).unlink()
    fallback = _cover(c, pid)
    assert fallback["missing"] and fallback["path"] == frame
    assert c.put(url, json={"path": "", "expected_revision": 1}).status_code == 204
    assert not _cover(c, pid)["missing"]
    assert path.is_file()


def test_cover_ownership_archive_and_paths(as_role, fresh_project, people):
    c = as_role("editor")
    pid, foreign = fresh_project("editor"), fresh_project("editor")
    url = f"/api/projects/{pid}/cover"
    ref = _media(pid)
    outsider = as_role("outsider")
    assert outsider.get(url + "s").status_code == 404
    request = {"path": ref, "expected_revision": 0}
    assert outsider.put(url, json=request).status_code == 404
    c.post(f"/api/projects/{pid}/members", json={"user_id": people["viewer"]["id"]})
    assert as_role("viewer").put(url, json=request).status_code == 403
    other = _media(foreign)
    for invalid in [other, "../" + ref, "/files/" + ref, "https://example.invalid/a.png"]:
        assert c.put(url, json={**request, "path": invalid}).status_code == 422
    (config.FILES_DIR / ref).unlink()
    (config.FILES_DIR / ref).symlink_to(config.FILES_DIR / other)
    assert not c.get(url + "s").json()
    assert c.put(url, json=request).status_code == 422
    assert c.patch(f"/api/projects/{pid}/status", json={"status": "archived"}).status_code == 200
    assert c.put(url, json={"path": "", "expected_revision": 0}).status_code == 409


def test_cards_active_scope_and_draft_is_not_delivery(as_role, fresh_project):
    c = as_role("editor")
    pid, archived = fresh_project("editor"), fresh_project("editor")
    url = "/api/project-cards"
    assert c.get(url, params={"ids": [pid] * 13}).status_code == 422
    assert c.get(url, params={"ids": -1}).status_code == 422
    assert as_role("outsider").get(url, params={"ids": pid}).json() == []
    assert c.get(url, params={"ids": pid}).json()[0]["focus"] is None
    c.patch(f"/api/projects/{archived}/status", json={"status": "archived"})
    for title in ("开场", "结尾"):
        episodes.create(pid, title)
    with get_conn() as conn:
        conn.execute("UPDATE episode SET status='done' WHERE project_id=?", (pid,))
    before = c.get("/api/context").json()
    cards = c.get(url, params={"ids": [pid, pid, archived]}).json()
    assert [p["project_id"] for p in cards] == [pid]
    assert cards[0]["episodes"] == 2 and cards[0]["delivered"] == 0 and cards[0]["focus"] == "script"
    assert c.get("/api/context").json() == before


def test_card_job_recovery_separates_history_and_other_project(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    one, two = fresh_project("editor"), fresh_project("editor")
    def job(pid):
        return jobs.create({"project_id": pid, "capability": "text", "kind": "text", "execution_mode": "local",
                            "provider_code": "seed", "model_code": "seed", "params": {}, "input_refs": []})["id"]
    old, new, failed, attention = job(one), job(one), job(two), job(two)
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed',superseded_by_job_id=? WHERE id=?", (new, old))
        conn.execute("UPDATE job SET status='succeeded',retry_of_job_id=? WHERE id=?", (old, new))
        conn.execute("UPDATE job SET status='failed' WHERE id=?", (failed,))
        conn.execute("UPDATE job SET status='needs_attention' WHERE id=?", (attention,))
    cards = c.get("/api/project-cards", params={"ids": [one, two]}).json()
    counts = {p["project_id"]: p["recovery"] for p in cards}
    assert counts[one]["failed"] == 0 and counts[one]["recovered"] == 1
    assert counts[two]["attention"] == counts[two]["failed"] == 1
    for pid in (one, two):
        assert counts[pid] == c.get(f"/api/projects/{pid}/production").json()["stats"]["recovery"]["counts"]
