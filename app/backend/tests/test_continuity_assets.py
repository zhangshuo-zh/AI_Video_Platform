"""跨镜对照按 ID 归组，当前分镜与合成时的资产快照互不覆盖。"""
import json
import uuid

import pytest

import deps
from db import transaction
from repositories.content import assets, episodes, shots, variants
from test_composition import _approve, _has_ffmpeg, stage  # noqa: F401
from test_shots import _episode

has_media = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


def _asset(pid, name="琴盒", kind="prop"):
    return assets.create(pid, kind, name, "内部描述", "内部提示词")["id"]


def _variant(aid, name):
    return variants.create(asset_id=aid, variant_type="outfit", name=name, prompt="形态提示词")["id"]


def _item(aid, name="琴盒", kind="prop", forms=()):
    return {"id": aid, "kind": kind, "name": name, "variants": [{"id": v, "name": n} for v, n in forms]}


def _without_assets(monkeypatch):
    original = deps.users.permissions_for
    monkeypatch.setattr(deps.users, "permissions_for", lambda user: original(user) - {"asset:read"})


def test_shot_list_groups_by_parent_and_filters_foreign_assets(as_role, fresh_project, monkeypatch):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    local, shared = _asset(pid), _asset(None)
    person, scene = _asset(pid, "琴师", "character"), _asset(pid, "码头", "scene")
    coat, shirt = _variant(person, "雨衣"), _variant(person, "外套")
    other = _asset(fresh_project("admin"), "外部角色", "character")
    wrong = _variant(other, "外部形态")
    # 旧数据只存形态编号，没有补父资产。混入越界引用也不能显示姓名。
    shots.create(eid, "第一镜", "", 1, [local, shared, scene, other], [coat, wrong])
    shots.create(eid, "第二镜", "", 1, [person], [shirt])
    shots.create(eid, "第三镜", "", 1, [])
    url = f"/api/episodes/{eid}/shots"
    assert as_role("outsider").get(url).status_code == 404
    reads = []
    for repo in (assets, variants):
        def tracked(*args, original=repo.get_many, **kwargs):
            reads.append(original)
            return original(*args, **kwargs)
        monkeypatch.setattr(repo, "get_many", tracked)
    response = c.get(url, params={"include_jobs": True})
    assert response.status_code == 200, response.text
    assert len(reads) == 2
    first, second, third = response.json()
    assert first["continuity_assets"] == [_item(local), _item(shared),
        _item(person, "琴师", "character", [(coat, "雨衣")]), _item(scene, "码头", "scene")]
    assert second["continuity_assets"] == [_item(person, "琴师", "character", [(shirt, "外套")])]
    assert first["variant_labels"][str(coat)] == "琴师 · 雨衣"
    assert third["continuity_assets"] == []
    assert "内部描述" not in response.text and "提示词" not in response.text and "外部" not in response.text
    basic = c.get(url).json()[0]
    assert basic["continuity_assets"] is None and basic["variant_labels"] == first["variant_labels"]
    _without_assets(monkeypatch)
    hidden = c.get(url, params={"include_jobs": True})
    assert hidden.status_code == 200
    assert all(s["continuity_assets"] is None and not s["variant_labels"] for s in hidden.json())
    assert "雨衣" not in hidden.text and "琴师" not in hidden.text


def _signed_with_refs(stage):
    pid = stage["project_id"]
    person = _asset(pid, "琴师", "character")
    coat = _variant(person, "雨衣")
    for sid, job in zip(stage["shot_ids"], stage["jobs"], strict=True):
        shots.update(sid, "演奏", "", 1, [person], [coat])
        _approve(job, pid, stage["user_id"])
    return person, coat


@has_media
def test_composition_preserves_continuity_and_old_timelines(as_role, stage):
    pid, eid = stage["project_id"], stage["episode_id"]
    actor, coat = _signed_with_refs(stage)
    c = as_role("editor")
    response = c.post(f"/api/projects/{pid}/compositions", json={"episode_id": eid})
    assert response.status_code == 201, response.text
    comp = response.json()
    detail = f"/api/compositions/{comp['id']}"
    expected = [_item(actor, "琴师", "character", [(coat, "雨衣")])]
    assert all(row["continuity_assets"] == expected for row in comp["timeline"]["shots"])
    assets.update(actor, project_id=pid, name="新名字", kind="character", summary="",
                  consistency_prompt="", aliases=[], tags=[])
    variants.update(coat, variant_type="outfit", name="新形态", prompt="", sort_order=1)
    live = c.get(f"/api/episodes/{eid}/shots?include_jobs=true").json()[0]
    assert live["continuity_assets"] == [_item(actor, "新名字", "character", [(coat, "新形态")])]
    for sid in stage["shot_ids"]:
        shots.update(sid, "新镜头", "", 1, [])
    variants.delete(coat)
    assets.delete(actor)
    frozen = c.get(detail).json()["timeline"]
    assert all(row["continuity_assets"] == expected for row in frozen["shots"])
    assert all(row["summary"] == "演奏" for row in frozen["shots"])
    # 老成片没有冻结字段，不能拿现在的名字和形态补回去。
    for row in frozen["shots"]:
        row.pop("continuity_assets")
    with transaction() as conn:
        conn.execute("UPDATE composition SET timeline_json=? WHERE id=?", (json.dumps(frozen), comp["id"]))
    assert c.get(detail).json()["timeline"]["shots"] == frozen["shots"]


@has_media
def test_composition_permissions_and_replay_scope(as_role, stage, monkeypatch, fresh_project):
    pid, eid = stage["project_id"], stage["episode_id"]
    _signed_with_refs(stage)
    url = f"/api/projects/{pid}/compositions"
    body = {"episode_id": eid, "idempotency_key": uuid.uuid4().hex}
    c = as_role("editor")
    with monkeypatch.context() as m:
        _without_assets(m)
        response = c.post(url, json=body)
        assert response.status_code == 201, response.text
        detail = f"/api/compositions/{response.json()['id']}"
        for result in (response, c.post(url, json=body), c.get(detail)):
            assert "continuity_assets" not in result.text and "雨衣" not in result.text
    assert c.get(detail).json()["timeline"]["shots"][0]["continuity_assets"][0]["name"] == "琴师"
    assert as_role("outsider").get(detail).status_code == 404
    other_pid = fresh_project("editor")
    for target in (pid, other_pid):
        other_episode = episodes.create(target, "另一集")["id"]
        replay = c.post(f"/api/projects/{target}/compositions", json={**body, "episode_id": other_episode})
        assert replay.status_code == 409 and "雨衣" not in replay.text
