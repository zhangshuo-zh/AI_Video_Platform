"""桌面设定证据跨标签页、版本与人工处置的边界。"""

import json

import pytest

import services
from repositories.content import assets, episodes, shots
from repositories.knowledge import knowledge
from repositories.projects import projects
from workspace import path_of


@pytest.fixture
def scene(people, as_role):
    user = people["admin"]
    pid = projects.create("设定证据", "", [], user["id"])["id"]
    eid = episodes.create(pid, "第一集")["id"]
    asset = assets.create(pid, "character", "岑听澜", "蓝衣", "", [])
    shot = shots.create(eid, "逆光回眸", "岑听澜回眸", 3, [])
    doc = services.create_document(
        pid, eid, "script", "证据", "海边\n传令官：退潮了。", user["name"]
    )
    return (
        as_role("admin"),
        f"/api/projects/{pid}/knowledge/consistency",
        shot,
        asset,
        doc,
    )


def scan(c, url, source):
    response = c.post(url + "/scan")
    assert response.status_code == 200, response.text
    return next(
        x
        for x in response.json()["issues"]
        if x["source_type"] == source and x["status"] == "open"
    )


def test_changed_text_is_not_a_new_decision(scene):
    c, url, _, _, doc = scene
    issue = scan(c, url, "document")
    data = issue["evidence"]
    assert (
        data["version"] == doc["version"]
        and data["line"] == 2
        and data["kind"] == "script"
    )
    path = path_of(doc["row"]["rel_path"])
    path.write_text("传令官：又涨潮了。\n")
    action = f"{url}/{issue['id']}/resolve"
    assert c.post(action, json={"action": "ignore"}).status_code == 409
    assert knowledge.get_issue(issue["id"])["status"] == "open"
    fresh = scan(c, url, "document")
    assert fresh["id"] != issue["id"]
    assert c.post(action, json={"action": "adopt"}).status_code == 404
    target = f"{url}/{fresh['id']}/resolve"
    assert (
        c.post(
            target, json={"action": "ignore", "expected_token": data["token"]}
        ).status_code
        == 409
    )
    assert (
        c.post(
            target,
            json={"action": "ignore", "expected_token": fresh["evidence"]["token"]},
        ).status_code
        == 200
    )
    path.write_text("传令官：再退！\n")
    new = scan(c, url, "document")
    assert new["id"] != fresh["id"]
    old = next(x for x in c.get(url).json() if x["id"] == fresh["id"])
    assert old["historical"] and old["status"] == "ignored"
    assert c.post(target, json={"action": "reopen"}).status_code == 409


def test_stale_shot_cannot_be_bound(scene):
    c, url, shot, asset, _ = scene
    issue = scan(c, url, "shot")
    assert issue["evidence"]["asset_ids"] == [asset["id"]]
    shots.update(shot["id"], "回眸", "岑听澜收伞", 4, [])
    assert (
        c.post(f"{url}/{issue['id']}/resolve", json={"action": "adopt"}).status_code
        == 409
    )
    assert not json.loads(shots.get(shot["id"])["asset_ids"])
    fresh = scan(c, url, "shot")
    target = f"{url}/{fresh['id']}/resolve"
    assert c.post(target, json={"action": "adopt"}).status_code == 200
    assert c.post(target, json={"action": "adopt"}).status_code == 409
    row = shots.get(shot["id"])
    assert row["prompt"] == "岑听澜收伞" and json.loads(row["asset_ids"]) == [
        asset["id"]
    ]


def test_binding_and_decision_roll_back_together(scene, monkeypatch):
    c, url, shot, _, _ = scene
    issue = scan(c, url, "shot")

    def crash(*args, **kwargs):
        raise RuntimeError("写入审阅决定失败")

    monkeypatch.setattr(knowledge, "resolve_issue", crash)
    with pytest.raises(RuntimeError, match="写入审阅决定失败"):
        services.resolve_consistency_issue(
            issue["project_id"],
            knowledge.get_issue(issue["id"]),
            action="adopt",
            user_id=None,
        )
    assert not json.loads(shots.get(shot["id"])["asset_ids"])
    assert knowledge.get_issue(issue["id"])["status"] == "open"
