"""已有拆解只产生候选。资产和镜头由用户选定，在同一个事务内确认。"""
import json

import pytest

import jobfiles
import workspace
from config import JOBS_DIR
from repositories.audio import clips
from repositories.content import assets, episodes, shots
from repositories.documents import documents
from repositories.extraction import runs
from repositories.jobs import jobs
from test_extraction import _make_doc


@pytest.fixture
def plan(fresh_project, as_role):
    doc, source, pid = _make_doc(fresh_project, "顾川走过长桥，停在桥头。")
    eid = episodes.create(pid, "上篇")["id"]
    raw = json.dumps({
        "characters": [{"name": "顾川", "evidence": {"quote": "顾川"}}],
        "scenes": [{"name": "长桥", "evidence": "长桥"}],
        "props": [{"name": "钟", "evidence": "不存在"}],
        "shots": [{"index": 1, "scene": "长桥", "summary": "顾川走过长桥", "asset_refs": ["顾川"],
                   "evidence": "走过长桥", "duration_hint": 3.5, "dialogue": ["等一等。"]},
                  {"index": 2, "summary": "停住", "evidence": "停在桥头"}],
    }, ensure_ascii=False)
    return as_role("editor"), pid, eid, f"/api/projects/{pid}/extract/import", {
        "doc_id": doc["id"], "base_version": source["version"], "raw": raw}


def load(c, url, data):
    response = c.post(url, json=data)
    assert response.status_code == 200, response.text
    run = response.json()
    return run, runs.items(run["id"])


def shot_url(run):
    return f"/api/extract/runs/{run['id']}/import-shots"


@pytest.mark.parametrize(("field", "scope"), [("name", "project"), ("identity_name", "all"), ("aliases", "project")])
def test_skip_existing_rechecks_visible_names_at_accept(plan, field, scope):
    c, pid, _, url, data = plan
    payload = json.loads(data["raw"])
    word = f"Ｇu Chuan{pid}"
    payload["characters"][0][field] = [word] if field == "aliases" else word
    _, rows = load(c, url, dict(data, raw=json.dumps(payload)))
    path = f"/api/extract/items/{rows[0]['id']}/accept"
    # 校对后另一窗口才创建。半角、空白、大小写或别名不同都应拦住批量入库。
    other = assets.create(pid if scope == "project" else None, "character", f"舟客{pid}", "",
                          "", [f"gU　CHUAN{pid}"], [])
    try:
        assert c.post(path, json={"skip_existing": True}).status_code == 409
        assert runs.get_item(rows[0]["id"])["status"] == "pending"
        # 用户明确选择单条新建时仍沿用原来的同范围正名规则。
        saved = c.post(path, json={})
        assert saved.status_code == 200 and saved.json()["asset"]["id"] != other["id"]
        assert "variant_id" not in saved.json()
    finally:
        if scope == "all":
            assets.delete(other["id"])


def test_skip_existing_ignores_other_kinds_and_other_projects(plan, fresh_project):
    c, pid, _, url, data = plan
    _, rows = load(c, url, data)
    assets.create(pid, "scene", "顾川", "", "")
    assets.create(fresh_project("editor"), "character", "顾川", "", "")
    response = c.post(f"/api/extract/items/{rows[0]['id']}/accept", json={"skip_existing": True})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("action", ["merge", "variant"])
def test_decision_checks_exact_target_and_returns_variant(plan, action):
    c, pid, _, url, data = plan
    _, rows = load(c, url, data)
    aid = assets.create(pid, "character", "舟客", "", "", [], ["重要"])["id"]
    path = f"/api/extract/items/{rows[0]['id']}/"
    if action == "merge":
        path += "merge"
        body = {"asset_id": aid}
    else:
        path += "accept"
        body = {"variant_asset_id": aid, "variant_name": "旧雨衣"}
    version = c.get(f"/api/assets/{aid}").json()["version"]
    assets.update(aid, kind="character", name="守桥者", summary="已核对", consistency_prompt="",
                  aliases=[], tags=["重要"], project_id=pid)
    assert c.post(path, json={**body, "seen_version": version}).status_code == 409
    assert runs.get_item(rows[0]["id"])["status"] == "pending"
    assert json.loads(assets.get(aid)["aliases"]) == []
    assert c.get(f"/api/assets/{aid}/variants").json() == []
    latest = c.get(f"/api/assets/{aid}").json()["version"]
    reply = c.post(path, json={**body, "seen_version": latest})
    assert reply.status_code == 200, reply.text
    assert reply.json()["asset"]["summary"] == "已核对" and reply.json()["asset"]["tags"] == ["重要"]
    if action == "variant":
        assert reply.json()["variant_id"] == c.get(f"/api/assets/{aid}/variants").json()[0]["id"]
    else:
        assert reply.json()["asset"]["aliases"] == ["顾川"]


def test_late_materialization_cannot_recreate_decided_items(plan):
    from services.extract_candidates import _extract_run_materialize
    c, _, _, url, data = plan
    run, rows = load(c, url, data)
    # 两个读取请求持有同一份待处理快照，较慢的一次在用户接受候选后才完成解析。
    snapshot = dict(runs.get_run(run["id"]), status="pending", materialized_at=None)
    assert c.post(f"/api/extract/items/{rows[0]['id']}/accept", json={}).status_code == 200
    _extract_run_materialize(snapshot)
    _extract_run_materialize(snapshot, FileNotFoundError("迟到的读取错误"))
    assert runs.get_run(run["id"])["status"] == "done"
    assert [r["id"] for r in runs.items(run["id"])] == [r["id"] for r in rows]
    assert runs.get_item(rows[0]["id"])["status"] == "accepted"


def test_legacy_candidates_match_preview_and_preserve_existing_content(plan):
    c, pid, _, url, data = plan
    run, _ = load(c, url, data)
    old = {"summary": "旧版简介", "consistency_prompt": "旧版提示词"}
    runs.insert_items(run["id"], [
        {"kind": "character", "payload": {"name": "顾川", **old}, "evidence": {"quote": "顾川"}},
        {"kind": "scene", "payload": {"name": "长桥", **old}, "evidence": {"quote": "长桥"}},
    ])
    character, scene = runs.items(run["id"])
    saved = c.post(f"/api/extract/items/{character['id']}/accept", json={}).json()["asset"]
    assert all(saved[field] == value for field, value in old.items())
    target = assets.create(pid, "scene", "断桥", "", "原有提示词")
    result = c.post(f"/api/extract/items/{scene['id']}/merge", json={"asset_id": target["id"]})
    merged = result.json()["asset"]
    assert merged["summary"] == old["summary"] and merged["consistency_prompt"] == "原有提示词"


@pytest.mark.parametrize("evidence", [{}, {"quote": " "}, {"quote": "正文无此人"}, ["顾川"]])
def test_unverified_candidate_cannot_create_merge_or_add_variant(plan, evidence):
    c, pid, _, url, data = plan
    run, _ = load(c, url, data)
    runs.insert_items(run["id"], [{"kind": "character", "payload": {"name": "顾川"}, "evidence": evidence}])
    row, = runs.items(run["id"])
    target = assets.create(pid, "character", "舟客", "", "")["id"]
    path = f"/api/extract/items/{row['id']}/"
    for action, body in [("accept", {}), ("accept", {"skip_existing": True}),
                         ("merge", {"asset_id": target}),
                         ("accept", {"variant_asset_id": target, "variant_name": "常服"})]:
        response = c.post(path + action, json=body)
        assert response.status_code == 409 and "原文证据" in response.text
        assert runs.get_item(row["id"])["status"] == "pending"
    assert len(assets.list_visible(pid, scope="project")) == 1
    assert json.loads(assets.get(target)["aliases"]) == []
    assert c.get(f"/api/assets/{target}/variants").json() == []
    assert c.post(path + "reject", json={}).status_code == 200


@pytest.mark.parametrize("invalid", ["scene", "shot"])
def test_missing_evidence_rolls_back_selected_import_only(plan, invalid):
    c, pid, eid, url, data = plan
    run, entries = load(c, url, data)
    items = [{"kind": r["kind"], "payload": json.loads(r["payload"]),
              "evidence": json.loads(r["evidence"])} for r in entries]
    bad_index = 1 if invalid == "scene" else 3
    items[bad_index]["evidence"] = {} if invalid == "scene" else {"quote": "不存在"}
    runs.insert_items(run["id"], items)
    rows = runs.items(run["id"])
    body = {"asset_item_ids": [r["id"] for r in rows[:2]], "include_dialogue": True}
    response = c.post(shot_url(run), json=body)
    assert response.status_code == 409 and "原文证据" in response.text
    assert not assets.list_visible(pid, scope="project")
    assert not shots.list_by_episode(eid) and not clips.list(pid)
    assert all(r["status"] == "pending" for r in runs.items(run["id"]))
    body.update(asset_item_ids=[rows[0]["id"]], item_ids=[rows[2]["id"]])
    saved = c.post(shot_url(run), json=body)
    assert saved.status_code == 200, saved.text
    assert runs.get_item(rows[bad_index]["id"])["status"] == "pending"


def test_global_merge_and_variant_require_manager_even_with_visible_name(plan):
    c, pid, _, url, data = plan
    _, rows = load(c, url, data)
    target = assets.create(None, "character", f"舟客{pid}", "", "")
    path = f"/api/extract/items/{rows[0]['id']}/"
    try:
        assert c.post(path + "merge", json={"asset_id": target["id"]}).status_code == 403
        assert c.post(path + "accept", json={"variant_asset_id": target["id"],
                                            "variant_name": "旧雨衣"}).status_code == 403
        assert runs.get_item(rows[0]["id"])["status"] == "pending"
    finally:
        assets.delete(target["id"])


def test_offline_candidates_reuse_only_current_version(plan, as_role):
    c, pid, eid, url, data = plan
    assert as_role("viewer").post(url, json=data).status_code == 403
    assert as_role("outsider").post(url, json=data).status_code == 404
    run, entries = load(c, url, data)
    assert not run["deduped"] and run["counts"]["pending"] == len(entries) == 4
    assert "1 条" in run["note"] and run["model_code"] == "local-json"
    job = jobs.get(run["job_id"])
    assert job["provider_code"] == "local-import" and job["status"] == "succeeded"
    assert jobfiles.artifact_at(job["result_paths_json"], 0).read_text() == data["raw"]
    assert not assets.list_visible(pid, scope="project") and not shots.list_by_episode(eid)
    second, _ = load(c, url, data)
    assert second["deduped"] and second["id"] == run["id"]
    assert len(runs.list_runs(pid)) == 1
    history = f"/api/projects/{pid}/extract/runs?doc_id="
    assert c.get(history + str(data["doc_id"])).json()[0]["id"] == run["id"]
    assert c.get(history + "999999").json() == []
    selected = {"include_dialogue": True, "asset_item_ids": [entries[0]["id"], entries[1]["id"]], "item_ids": [entries[2]["id"]]}
    response = c.post(shot_url(run), json=selected)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["created_asset_ids"]) == result["matched_assets"] == 2
    row, = shots.list_by_episode(eid)
    clip, = clips.list(pid)
    assert [clip["id"]] == result["dialogue_clip_ids"] and clip["job_id"] is None
    assert (clip["speaker"], clip["text"], clip["shot_id"]) == ("顾川", "等一等。", row["id"])
    assert row["duration"] == 3.5 and set(json.loads(row["asset_ids"])) == set(result["created_asset_ids"])
    assert runs.get_item(entries[3]["id"])["status"] == "pending"
    assert c.post(shot_url(run), json=selected).status_code == 409
    assert len(shots.list_by_episode(eid)) == 1


def test_project_character_takes_priority_over_global_namesake(plan):
    from services.audio import _character_index

    c, pid, _, url, data = plan
    run, entries = load(c, url, data)
    shared = assets.create(None, "character", "顾川", "", "", [])
    try:
        result = c.post(shot_url(run), json={"asset_item_ids": [entries[0]["id"]],
                                             "item_ids": [entries[2]["id"]], "include_dialogue": True})
        assert result.status_code == 200, result.text
        local, = result.json()["created_asset_ids"]
        row = shots.get(result.json()["created_shot_ids"][0])
        assert json.loads(row["asset_ids"]) == [local]
        assert clips.list(pid)[0]["speaker"] == "顾川"
        assert _character_index(pid)[0]["顾川"]["asset_id"] == local
    finally:
        assets.delete(shared["id"])


def test_draft_dialogue_opt_in_and_atomic(plan, monkeypatch):
    c, pid, eid, url, data = plan
    run, entries = load(c, url, data)

    def fail(**kwargs):
        raise RuntimeError("台词写入失败")

    monkeypatch.setattr(clips, "create", fail)
    with pytest.raises(RuntimeError, match="台词写入失败"):
        c.post(shot_url(run), json={"asset_item_ids": [entries[0]["id"]], "include_dialogue": True})
    assert not assets.list_visible(pid, scope="project") and not shots.list_by_episode(eid)
    assert c.post(shot_url(run), json={}).json()["dialogue_clip_ids"] == []
    assert len(shots.list_by_episode(eid)) == 2 and not clips.list(pid)


def test_batch_never_crosses_runs_or_partially_writes(plan):
    c, pid, eid, url, data = plan
    run, entries = load(c, url, data)
    _, another = load(c, url, data | {"raw": data["raw"].replace("停住", "驻足")})
    for bad in (another[1]["id"], entries[2]["id"]):
        r = c.post(shot_url(run), json={"asset_item_ids": [entries[0]["id"], bad]})
        assert r.status_code == 409
        assert not assets.list_visible(pid, scope="project") and not shots.list_by_episode(eid)
    assets.create(pid, "scene", "长桥", "", "", [])
    response = c.post(shot_url(run), json={"asset_item_ids": [e["id"] for e in entries[:2]]})
    assert response.status_code == 409 and len(assets.list_visible(pid, scope="project")) == 1
    assert not shots.list_by_episode(eid) and runs.get_item(entries[0]["id"])["status"] == "pending"


def test_conflict_block_stale_import_and_unselected_episode(plan):
    c, pid, eid, url, data = plan
    run, rows = load(c, url, data)
    episodes.create(pid, "下篇")
    assert c.post(shot_url(run), json={}).status_code == 422
    doc = documents.get(data["doc_id"])
    workspace.atomic_write(doc["rel_path"], "替换原稿")
    assert c.post(url, json=data).status_code == 409
    assert c.post(shot_url(run), json={"episode_id": eid}).status_code == 409
    assert c.post(f"/api/extract/items/{rows[0]['id']}/accept", json={}).status_code == 409
    documents.delete(doc["id"])
    assert c.post(shot_url(run), json={"episode_id": eid}).status_code == 409
    assert not shots.list_by_episode(eid)


def test_shared_dialogue_rules_and_multiple_speakers():
    from dialogue import dialogue_line
    from services.audio import _resolve_character_voice

    names = {"北风": {}, "沉舟": {}}
    speakers = list(names)
    assert dialogue_line("北风（低声）：等一等。", names, speakers) == ("北风", "等一等。")
    assert dialogue_line("路上有两个人。", names, speakers) is None
    assert dialogue_line("等一等。", names, speakers, explicit=True) == ("", "等一等。")
    assert dialogue_line("北风：等一等。", names, speakers, explicit=True) == ("北风", "等一等。")
    assert dialogue_line("沉舟（少年）：等一等。", {"沉舟（少年）": {}}, speakers) == ("沉舟（少年）", "等一等。")
    assert _resolve_character_voice(1, "画外", 1, by_name=names, by_id={1: {"asset_name": "北风"}}) == ("画外", {})


def test_bad_candidates_and_failed_registration_leave_no_artifacts(plan, monkeypatch):
    c, pid, eid, url, data = plan
    for raw in ("{bad}", "[]", '{"shots":[{"summary":"桥","evidence":"无此句"}]}', "汉"*400000):
        assert c.post(url, json=data | {"raw": raw}).status_code == 422
    before = set(JOBS_DIR.iterdir()) if JOBS_DIR.exists() else set()

    def fail(*args):
        raise RuntimeError("模拟候选落库失败")

    monkeypatch.setattr(runs, "insert_items", fail)
    with pytest.raises(RuntimeError, match="模拟候选落库失败"):
        c.post(url, json=data)
    assert not runs.list_runs(pid) and set(JOBS_DIR.iterdir()) == before
