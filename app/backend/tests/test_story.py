"""Story centre: versioned evidence, scoped links, ordering and safe deletion."""
from uuid import uuid4

import pytest

import services
from repositories.content import assets, episodes, shots
from repositories.projects import projects


@pytest.fixture
def desk(as_role, people):
    c = as_role("admin")
    pid = projects.create("潮汐" + uuid4().hex[:8], "", [], people["admin"]["id"])["id"]
    return c, pid, f"/api/projects/{pid}/knowledge/story"


def test_relation_scope_and_world_review(desk, people):
    c, pid, url = desk
    other = projects.create("隔离项目", "", [], people["admin"]["id"])["id"]
    a, b, prop, foreign = [assets.create(p, k, name, "", "")["id"] for p, k, name in (
        (pid, "character", "岑听澜"), (pid, "character", "季秋芜"),
        (pid, "prop", "潮针"), (other, "character", "同名角色"))]
    world = {"kind": "world", "title": "潮汐法则", "body": "退潮后方可进城"}
    wid = c.post(url, json=world).json()["id"]
    rule = f"{url}/{wid}"
    relation = {"kind": "relation", "title": "引路人", "rule_id": wid, "basis": {"rule": 1}}
    for invalid in ([a], [b, b], [foreign, b], [a, prop], [b, a, foreign]):
        assert c.post(url, json={**relation, "asset_ids": invalid}).status_code == 422
    valid = {**relation, "asset_ids": [b, a, prop]}
    item = c.post(url, json=valid).json()
    assert item["asset_ids"] == [b, a, prop] and not item["warnings"]
    assert c.delete(rule + "?expected_revision=1").status_code == 409
    edit = {**world, "expected_revision": 1, "body": "涨潮后才能进城"}
    assert c.put(rule, json=edit).json()["revision"] == 2
    assert c.put(rule, json=edit).status_code == 409
    assert c.post(url, json=valid).status_code == 409
    entry = f"{url}/{item['id']}"
    assert c.put(entry, json=edit).status_code == 422
    assert c.get(url).json()["entries"][0]["warnings"] == ["世界观已更新"]
    bundle = c.get(url.replace("/story", "/notebooklm-bundle")).text
    assert "季秋芜 → 岑听澜" in bundle and "涨潮后才能进城" in bundle and "世界观已更新" in bundle
    assert c.delete(entry + "?expected_revision=1").status_code == 204
    assert c.delete(entry + "?expected_revision=1").status_code == 404
    assert c.delete(rule + "?expected_revision=1").status_code == 409
    assert c.delete(rule + "?expected_revision=2").status_code == 204


def test_flashback_source_change_and_deletion(desk, people):
    c, pid, url = desk
    ep, other = [episodes.create(pid, title)["id"] for title in ("夜航", "追忆")]
    shot = shots.create(ep, "晚潮", "", 3, [])
    services.create_document(pid, ep, "script", "晚潮", "海岸", people["admin"]["name"])
    doc = c.get(url).json()["documents"][0]
    event = {"kind": "event", "title": "晚潮", "episode_id": ep, "document_id": doc["id"],
             "shot_id": shot["id"], "story_order": 30, "concern": "日期存疑"}
    assert c.post(url, json=event).status_code == 409
    event["basis"] = {"document": doc["git_commit"], "shot": shot["revision"]}
    assert c.post(url, json={**event, "episode_id": other}).status_code == 422
    assert c.post(url, json={**event, "episode_id": other, "shot_id": None}).status_code == 422
    assert c.post(url, json=event).status_code == 201
    early = {"kind": "event", "title": "初遇", "story_order": 10, "episode_id": other}
    assert c.post(url, json=early).status_code == 201
    shots.update(shot["id"], "已改镜", "", 3, [])
    data = c.get(url).json()
    assert [r["title"] for r in data["entries"]] == ["初遇", "晚潮"]
    assert data["entries"][1]["warnings"] == ["分镜已更新"]
    assert c.post(url, json=event).status_code == 409
    shots.delete(shot["id"])
    item = c.get(url).json()["entries"][1]
    assert item["concern"] == "日期存疑" and "分镜不存在" in item["warnings"][0]
    assert c.post(url, json=event).status_code == 422
    assert c.delete(url + "/" + str(item["id"])).status_code == 422
