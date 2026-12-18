"""W13：文本抽取候选。

三层：纯文本解析（证据必须逐字）、Job 闭环（假 HTTP，真子进程）、
人工确认（入库／合并／驳回、版本失效、去重与权限）。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import extraction
import services
import worker
from db import get_conn
from repositories.content import assets
from repositories.jobs import jobs as job_repo

SECRET = "sk-w13-test-secret"
CONTENT = ("掌灯人站在灯市口，手里提着一盏没点的灯。\n"
           "灯市从河岸一直排到城门，夜里没有风。\n"
           "他把灯举过头顶，说：你迟了三年。\n")

REPLY = {
    "characters": [{
        "name": "掌灯人", "aliases": ["提灯的老者"], "role": "配角",
        "appearance": "身形瘦高，常提一盏没点的灯", "personality": "寡言",
        "suggested_prompt": "瘦高老者，平涂赛璐璐，暖灰主色",
        "confidence": 0.86,
        "evidence": {"quote": "掌灯人站在灯市口"},
    }],
    "scenes": [{
        "name": "灯市", "time_of_day": "夜", "weather": "无风",
        "description": "河岸到城门的长街，两侧挂满纸灯",
        "suggested_prompt": "夜晚长街，密集纸灯，暖光",
        "confidence": 0.9,
        "evidence": {"quote": "灯市从河岸一直排到城门"},
    }],
    "props": [{
        "name": "没点的灯", "description": "竹骨纸面，灯芯干枯",
        "suggested_prompt": "竹骨纸灯，未点亮，暖灰调", "confidence": 0.8,
        "evidence": {"quote": "提着一盏没点的灯"},
    }],
    "shots": [{
        "index": 1, "scene": "灯市", "summary": "掌灯人举灯等在灯柱下",
        "shot_size": "中景", "camera_move": "固定",
        "dialogue": ["你迟了三年。"], "duration_hint": 5,
        "asset_refs": ["掌灯人", "灯市"], "confidence": 0.7,
        "evidence": {"quote": "他把灯举过头顶"},
    }],
}


class _Chat(BaseHTTPRequestHandler):
    """只认 /chat/completions；回包由 server.reply 决定。"""

    def log_message(self, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.headers.get("Authorization") != f"Bearer {SECRET}":
            self._json(401, {"error": {"message": "bad key", "code": "invalid_api_key"}})
            return
        self._json(200, {
            "id": "chatcmpl-w13", "model": "deepseek-flash",
            "choices": [{"message": {"content": self.server.reply},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 40,
                      "total_tokens": 100},
        })

    def _json(self, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def text_ai(monkeypatch, provider_state):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    server.reply = json.dumps(REPLY, ensure_ascii=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    monkeypatch.setenv("DEEPSEEK_BASE_URL",
                       f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with get_conn() as conn:
        conn.execute("UPDATE provider_config SET is_default = 0 WHERE capability = 'text'")
        conn.execute(
            """UPDATE provider_config
                  SET provider = 'deepseek', model = 'deepseek-flash',
                      enabled = 1, is_default = 1, key_env = 'DEEPSEEK_API_KEY'
                WHERE capability = 'text' AND backend = 'cloud'""")
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _make_doc(fresh_project, content=CONTENT, title="W13 抽取稿"):
    pid = fresh_project("editor")
    made = services.create_document(pid, None, "novel", title, content, "测试账号")
    return made["row"], services.read_content(made["row"]), pid


def _body(pid, doc_id, **extra):
    body = {
        "project_id": pid, "doc_id": doc_id, "instruction": "",
        "estimate": {"quantity": 0.011, "unit": "million_token",
                     "unit_price_micros": 8_000_000, "currency": "CNY",
                     "source": "测试价"},
        "user_confirmed_cloud": True,
    }
    body.update(extra)
    return body


def _submit(client, pid, doc_id, **extra):
    return client.post(f"/api/projects/{pid}/extract/runs",
                       json=_body(pid, doc_id, **extra))


def _drain(job_id=None, tries=6):
    """跑掉队列里的活。按 job id 等它真的终态，避免上一轮排队作业插队。"""
    terminal = {"succeeded", "failed", "cancelled", "needs_attention"}
    for _ in range(tries):
        worker.run_once("w13-test-worker")
        if job_id is None:
            return
        _row = job_repo.get(job_id)
        if _row is not None and _row["status"] in terminal:
            return
    return


# ---------- 纯文本 ----------

def test_解析剥掉代码块并按原文找回证据():
    raw = "```json\n" + json.dumps(REPLY, ensure_ascii=False) + "\n```"
    items, note = extraction.parse_output(CONTENT, raw)
    assert len(items) == 4
    quote = items[0]["evidence"]["quote"]
    assert CONTENT[items[0]["evidence"]["start"]:items[0]["evidence"]["end"]] == quote
    assert "4 条候选" in note


def test_证据不是原文就丢掉这一条():
    broken = json.loads(json.dumps(REPLY))
    broken["characters"][0]["evidence"]["quote"] = "掌灯人站在城门口"
    items, note = extraction.parse_output(CONTENT, json.dumps(broken, ensure_ascii=False))
    assert [i["kind"] for i in items] == ["scene", "prop", "shot"]
    assert "跳过" in note


def test_非_JSON_与空正文都拒():
    with pytest.raises(extraction.ExtractInvalid):
        extraction.parse_output(CONTENT, "好的，我来抽取：")
    with pytest.raises(extraction.ExtractInvalid):
        extraction.build_prompt("空稿", "   ")


def test_镜头候选导出_Markdown():
    items, _ = extraction.parse_output(CONTENT, json.dumps(REPLY, ensure_ascii=False))
    md = extraction.shots_markdown("第一章", items)
    assert md.startswith("# 第一章 · 镜头候选")
    assert "掌灯人举灯等在灯柱下" in md and "你迟了三年。" in md


# ---------- Job 闭环 ----------

def test_并发提交相同抽取只建一个付费作业和一次运行(
        as_role, fresh_project, clean_queue, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from db import in_transaction
    from services import extract_candidates

    doc, _, pid = _make_doc(fresh_project)
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    gate = threading.Barrier(2, timeout=5)
    price = extract_candidates.resolve_text_job_cost
    find = services.extraction_runs.find_recent

    def price_together(*args, **kwargs):
        assert not in_transaction()
        result = price(*args, **kwargs)
        gate.wait()
        return result

    def find_together(*args, **kwargs):
        result = find(*args, **kwargs)
        # 稳定复现两个请求都在写事务外查空的窗口。事务内不可等另一个写者。
        if not in_transaction():
            gate.wait()
        return result

    def submit(_):
        response = _submit(as_role("editor"), pid, doc["id"], force=False,
                           provider="deepseek", model="deepseek-flash")
        assert response.status_code == 202, response.text
        return response.json()

    monkeypatch.setattr(extract_candidates, "resolve_text_job_cost", price_together)
    monkeypatch.setattr(services.extraction_runs, "find_recent", find_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(submit, range(2))
    with get_conn() as conn:
        jobs = conn.execute("SELECT id FROM job WHERE project_id = ?", (pid,)).fetchall()
        runs = conn.execute("SELECT id FROM extraction_run WHERE doc_id = ?", (doc["id"],)).fetchall()
    assert (len(jobs), len(runs)) == (1, 1)
    assert first["job_id"] == second["job_id"] == jobs[0]["id"]
    assert first["id"] == second["id"] == runs[0]["id"]
    assert {first["deduped"], second["deduped"]} == {True, False}


def test_相同抽取复用前仍需确认计费且满24小时后重新建单(
        as_role, fresh_project, clean_queue, monkeypatch):
    doc, _, pid = _make_doc(fresh_project)
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    client = as_role("editor")
    route = {"provider": "deepseek", "model": "deepseek-flash"}
    first = _submit(client, pid, doc["id"], **route)
    assert first.status_code == 202, first.text
    denied = _submit(client, pid, doc["id"], user_confirmed_cloud=False, **route)
    assert denied.status_code == 422 and "确认" in denied.text
    with get_conn() as conn:
        conn.execute("UPDATE extraction_run SET created_at = datetime('now','localtime','-1 day') "
                     "WHERE id = ?", (first.json()["id"],))
    again = _submit(client, pid, doc["id"], **route)
    assert again.status_code == 202, again.text
    assert again.json()["deduped"] is False
    assert again.json()["job_id"] != first.json()["job_id"]


def test_提交去重_抽完落候选_并冻结版本(as_role, text_ai, fresh_project, clean_queue):
    doc, data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    first = _submit(c, pid, doc["id"])
    assert first.status_code == 202, first.text
    run1 = first.json()
    assert run1["deduped"] is False and run1["base_version"] == data["version"]

    second = _submit(c, pid, doc["id"])
    assert second.status_code == 202
    assert second.json()["deduped"] is True
    assert second.json()["id"] == run1["id"]

    _drain(run1["job_id"])
    got = c.get(f"/api/extract/runs/{run1['id']}")
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["status"] == "done" and view["counts"]["pending"] == 4
    assert view["stale"] is False
    assert view["cost_micros"] and view["billable_status"] == "pending_reconciliation"

    items = c.get(f"/api/extract/runs/{run1['id']}/items").json()
    kinds = [i["kind"] for i in items]
    assert kinds == ["character", "scene", "prop", "shot"]
    for item in items:
        assert CONTENT[item["evidence"]["start"]:item["evidence"]["end"]] == item["evidence"]["quote"]


def test_确认入资产_重复确认_409_镜头候选不能入库(as_role, text_ai, fresh_project, clean_queue):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    items = c.get(f"/api/extract/runs/{run['id']}/items").json()
    character = next(i for i in items if i["kind"] == "character")
    shot = next(i for i in items if i["kind"] == "shot")

    made = c.post(f"/api/extract/items/{character['id']}/accept",
                  json={"summary": "人工改过的简介"})
    assert made.status_code == 200, made.text
    asset = made.json()["asset"]
    assert asset["kind"] == "character" and asset["summary"] == "人工改过的简介"
    assert asset["aliases"] == ["提灯的老者"]

    again = c.post(f"/api/extract/items/{character['id']}/accept", json={})
    assert again.status_code == 409

    bad = c.post(f"/api/extract/items/{shot['id']}/accept", json={})
    assert bad.status_code == 422


def test_合并进已有资产_只补空值(as_role, text_ai, fresh_project, clean_queue):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    existing = assets.create(pid, "scene", "灯市旧名", "", "人写的提示词", [], [])
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    items = c.get(f"/api/extract/runs/{run['id']}/items").json()
    scene = next(i for i in items if i["kind"] == "scene")

    merged = c.post(f"/api/extract/items/{scene['id']}/merge",
                    json={"asset_id": existing["id"]})
    assert merged.status_code == 200, merged.text
    target = merged.json()["asset"]
    assert "灯市" in target["aliases"] and target["name"] == "灯市旧名"
    assert target["consistency_prompt"] == "人写的提示词"   # 不覆盖人写的


def test_驳回留记录_原文改了旧证据作废(as_role, text_ai, fresh_project, clean_queue):
    doc, data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    items = c.get(f"/api/extract/runs/{run['id']}/items").json()
    prop = next(i for i in items if i["kind"] == "prop")

    rejected = c.post(f"/api/extract/items/{prop['id']}/reject",
                      json={"reason": "同一个人，已在第 3 章建过"})
    assert rejected.status_code == 200
    assert rejected.json()["item"]["status"] == "rejected"

    # 改正文之后，run 立刻标 stale；剩下待处理的候选不能再按旧证据入库
    services.save_content(doc, "改过的正文。\n", data["version"], "测试账号",
                          as_role.id("editor"))
    view = c.get(f"/api/extract/runs/{run['id']}").json()
    assert view["stale"] is True
    remaining = c.get(f"/api/extract/runs/{run['id']}/items?status=pending").json()
    assert remaining
    blocked = c.post(f"/api/extract/items/{remaining[0]['id']}/accept", json={})
    assert blocked.status_code == 409


def test_镜头候选导出接口(as_role, text_ai, fresh_project, clean_queue):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    md = c.get(f"/api/extract/runs/{run['id']}/shots.md")
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "镜头候选" in md.text and "灯市" in md.text


def test_权限与跨项目(as_role, text_ai, fresh_project):
    doc, _data, pid = _make_doc(fresh_project)
    assert as_role("viewer").post(
        f"/api/projects/{pid}/extract/runs", json=_body(pid, doc["id"])
    ).status_code == 403
    assert as_role("outsider").post(
        f"/api/projects/{pid}/extract/runs", json=_body(pid, doc["id"])
    ).status_code == 404

    run = _submit(as_role("editor"), pid, doc["id"]).json()
    assert as_role("outsider").get(f"/api/extract/runs/{run['id']}").status_code == 404


def test_作业失败时运行也失败(as_role, text_ai, fresh_project, clean_queue, monkeypatch):
    doc, _data, pid = _make_doc(fresh_project)
    text_ai.reply = "这不是 JSON"
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    view = c.get(f"/api/extract/runs/{run['id']}").json()
    assert view["status"] == "parse_failed"
    assert "JSON" in view["note"]


def test_建运行那一步崩了不会留下孤儿付费作业(as_role, text_ai, fresh_project,
                                            clean_queue, monkeypatch):
    """裁定 D2：Job 行与抽取运行行必须在同一个事务里落。

    反证方式：把 `create_run` 换成必炸的函数，再数库里多了几条 job。
    收口之前这一步会多出 1 条——云端、`pending_reconciliation`，
    成本账上有这笔钱，抽取页却找不到它属于哪一次运行（run 没建成）。
    那正是"付了费却没人认领"的一种账。
    """
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")

    def count_jobs():
        with get_conn() as conn:
            return conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]

    before = count_jobs()

    def boom(**kwargs):
        raise RuntimeError("模拟建运行那一步崩溃")

    original = services.extraction_runs.create_run
    monkeypatch.setattr(services.extraction_runs, "create_run", boom)
    # TestClient 会把服务端异常原样抛出来，所以这里必须接住
    with pytest.raises(RuntimeError):
        _submit(c, pid, doc["id"])
    assert count_jobs() == before, "第二步崩了，第一步的 Job 行没跟着回滚"

    # 修好之后同一份输入还能正常提交：回滚没有把库留在半套状态上。
    # 这里手动还原而不是 monkeypatch.undo()——undo 会把 text_ai fixture 设的
    # DEEPSEEK_API_KEY 一起撤掉，于是"修好之后"反而变成"环境没了"，测的不是同一件事。
    monkeypatch.setattr(services.extraction_runs, "create_run", original)
    r = _submit(c, pid, doc["id"])
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["deduped"] is False and body["job_id"], body
    assert count_jobs() == before + 1


def test_作业停在待核对时抽取运行不许永远显示抽取中(as_role, text_ai, fresh_project, clean_queue):
    """`_extract_run_materialize` 原来只认 failed/cancelled 两个终态。

    作业转成 `needs_attention`（产物在、要人核对）时它直接 return，于是这条抽取
    运行永远挂在 pending，界面上一直"抽取中"，而那条作业其实早就停下来了——
    人等到最后只会以为平台卡住，看不到"先去核对"这句真话。
    """
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()

    claimed = job_repo.claim_next("w13-attention", 60)
    assert claimed is not None and claimed["id"] == run["job_id"]
    job_repo.needs_attention(run["job_id"], "w13-attention", "output_unverified",
                             "产物要人先看一眼", reason="云端结果可疑，等人工核对")

    view = c.get(f"/api/extract/runs/{run['id']}").json()
    assert view["status"] == "failed", f"还挂在 {view['status']}，界面会继续显示抽取中"
    # 原因写在 run 自己的 note 里（set_status 的第三个参数），
    # error_message 那一列来自联表的 job 行——两份都要能看见，各说各的事
    assert "待核对" in view["note"], view["note"]
    assert view["error_message"] == "产物要人先看一眼"


def test_character_identity_hints_keep_source_evidence():
    raw = {"characters": [{**REPLY["characters"][0], "identity_name": "掌灯人",
                           "variant_name": "雨夜外套"}]}
    items, _ = extraction.parse_output(CONTENT, json.dumps(raw, ensure_ascii=False))
    row = items[0]
    assert row["payload"]["identity_name"] == "掌灯人"
    assert row["payload"]["variant_name"] == "雨夜外套"
    assert CONTENT[row["evidence"]["start"]:row["evidence"]["end"]] == row["evidence"]["quote"]


def test_accept_candidate_as_one_variant_of_an_existing_character(as_role, text_ai, fresh_project, clean_queue):
    doc, _, pid = _make_doc(fresh_project)
    client = as_role("editor")
    existing = assets.create(pid, "character", "灯市老者", "正式设定", "", [], [])
    run = _submit(client, pid, doc["id"]).json()
    _drain(run["job_id"])
    items = client.get(f"/api/extract/runs/{run['id']}/items").json()
    character = next(item for item in items if item["kind"] == "character")
    url = f"/api/extract/items/{character['id']}/accept"
    payload = {"variant_asset_id": existing["id"], "variant_name": "雨夜外套"}
    accepted = client.post(url, json=payload)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["asset"]["summary"] == "正式设定"
    assert accepted.json()["item"]["status"] == "accepted"
    assert client.post(url, json=payload).status_code == 409
    rows = client.get(f"/api/assets/{existing['id']}/variants").json()
    assert [row["name"] for row in rows] == ["雨夜外套"]


def test_history_reads_each_source_once_and_groups_counts(as_role, fresh_project, monkeypatch):
    import db
    import jobfiles
    from repositories.extraction import runs
    from services import extract_candidates

    doc, data, pid = _make_doc(fresh_project)
    other = services.create_document(pid, None, "novel", "缺失的稿件", CONTENT, "测试账号")["row"]
    path = f"/api/projects/{pid}/extract/runs"
    client = as_role("editor")
    ids = []
    for idx in range(30):
        source = other if idx == 0 else doc
        base = "历史版本" if idx == 1 else data["version"]
        job = job_repo.create({"project_id": pid, "capability": "text", "kind": "text",
                               "execution_mode": "local", "provider_code": "mock", "model_code": "mock"})
        run = runs.create_run(project_id=pid, doc_id=source["id"], job_id=job["id"],
                              doc_title=source["title"], base_version=base, content_hash=base,
                              model_code="mock", prompt_version="1", created_by=None)
        ids.append(run["id"])
        if idx in (0, 1, 2):
            _, out = jobfiles.ensure_dirs(job["id"])
            reply = out / "result.json"
            reply.write_text(json.dumps(REPLY, ensure_ascii=False), encoding="utf-8")
            with get_conn() as conn:
                conn.execute("UPDATE job SET status='succeeded', result_paths_json=? WHERE id=?",
                             (json.dumps([jobfiles.relative(reply)]), job["id"]))
        else:
            runs.set_status(run["id"], "done", materialized=True)
    runs.insert_items(ids[-1], [{"kind": "scene", "payload": {}, "evidence": {}}])
    item = runs.items(ids[-1])[0]
    assert runs.decide(item["id"], "rejected", None)

    reads = []
    statements = []
    original_read = extract_candidates.read_content
    original_connect = db._connect

    def read(doc_row):
        reads.append(doc_row["rel_path"])
        if doc_row["rel_path"] == other["rel_path"]:
            raise FileNotFoundError("测试缺失的稿件")
        return original_read(doc_row)

    def connect():
        conn = original_connect()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(extract_candidates, "read_content", read)
    monkeypatch.setattr(db, "_connect", connect)
    listed = client.get(path)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [row["id"] for row in body] == ids[::-1]
    assert sorted(reads) == sorted([doc["rel_path"], other["rel_path"]])
    by_id = {row["id"]: row for row in body}
    assert by_id[ids[0]]["status"] == "parse_failed" and by_id[ids[0]]["current_version"] == ""
    assert by_id[ids[1]]["status"] == "parse_failed" and by_id[ids[1]]["stale"]
    assert by_id[ids[2]]["status"] == "done" and by_id[ids[2]]["counts"]["pending"] == 4
    assert by_id[ids[-1]]["counts"] == {"pending": 0, "accepted": 0, "merged": 0, "rejected": 1}
    assert sum(by_id[ids[-2]]["counts"].values()) == 0

    statements.clear()
    reads.clear()
    assert client.get(path).json() == body
    summary_selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")
                       and any(table in sql.lower() for table in ("extraction_run", "extraction_item", "from document"))]
    assert len(summary_selects) == 2, summary_selects
    assert sorted(reads) == sorted([doc["rel_path"], other["rel_path"]])
    assert client.get(f"/api/extract/runs/{ids[2]}").json() == by_id[ids[2]]


@pytest.mark.parametrize("action", ["accept", "merge"])
def test_candidate_conflict_rolls_back_asset(action, as_role, text_ai, fresh_project, clean_queue, monkeypatch):
    from repositories.extraction import runs

    doc, _, pid = _make_doc(fresh_project)
    c = as_role("editor")
    run = _submit(c, pid, doc["id"]).json()
    _drain(run["job_id"])
    items = c.get(f"/api/extract/runs/{run['id']}/items").json()
    iid = next(item["id"] for item in items if item["kind"] == "scene")
    existing = assets.create(pid, "scene", "旧灯市", "", "", [], [])
    before = dict(assets.get(existing["id"]))
    body = {"asset_id": existing["id"]} if action == "merge" else {}
    url = f"/api/extract/items/{iid}/{action}"
    with monkeypatch.context() as patch:
        patch.setattr(runs, "decide", lambda *args: False)
        assert c.post(url, json=body).status_code == 409
    assert runs.get_item(iid)["status"] == "pending"
    assert not assets.exists_name(pid, "scene", "灯市")
    assert dict(assets.get(existing["id"])) == before
    assert c.post(url, json=body).status_code == 200


def test_extract_and_git_errors_keep_local_details_private(as_role, fresh_project, monkeypatch):
    import gitrepo

    doc, _, pid = _make_doc(fresh_project)
    client = as_role("editor")
    private = "/Users/secret-owner/private manuscript/a.txt"

    def fail_git(*args):
        raise gitrepo.GitError(f"fatal: {private}")

    def fail_read(*args):
        raise OSError(f"无法访问 {private}")

    monkeypatch.setattr(gitrepo, "diff", fail_git)
    result = client.get(f"/api/documents/{doc['id']}/versions/{'a' * 40}/diff")
    assert result.status_code == 404 and "差异" in result.text and "secret-owner" not in result.text
    monkeypatch.setattr(services, "read_content", fail_read)
    result = client.get(f"/api/projects/{pid}/extract/options?doc_id={doc['id']}")
    assert result.status_code == 422 and "读取" in result.text and "secret-owner" not in result.text


def test_修改额外要求与忽略缓存开关不再误命中24小时去重(
        as_role, text_ai, fresh_project, clean_queue):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")

    r1 = _submit(c, pid, doc["id"], instruction="只抽人物")
    assert r1.status_code == 202, r1.text
    run1 = r1.json()
    assert run1["deduped"] is False

    # 同一额外要求命中 24h 去重
    r1_dup = _submit(c, pid, doc["id"], instruction="只抽人物")
    assert r1_dup.status_code == 202
    assert r1_dup.json()["deduped"] is True and r1_dup.json()["id"] == run1["id"]

    # 修改额外要求 -> 必须创建新的抽取任务，不命中旧缓存
    r2 = _submit(c, pid, doc["id"], instruction="重点抽场景与道具")
    assert r2.status_code == 202
    run2 = r2.json()
    assert run2["deduped"] is False and run2["id"] != run1["id"]

    # 显式传 force=True -> 即使完全相同也跳过缓存重抽
    r3 = _submit(c, pid, doc["id"], instruction="重点抽场景与道具", force=True)
    assert r3.status_code == 202
    run3 = r3.json()
    assert run3["deduped"] is False and run3["id"] != run2["id"]

    # 失败/解析失败的 run 不应拦截后续重抽
    text_ai.reply = "坏输出"
    _drain(run3["job_id"])
    assert c.get(f"/api/extract/runs/{run3['id']}").json()["status"] == "parse_failed"
    r4 = _submit(c, pid, doc["id"], instruction="重点抽场景与道具")
    assert r4.status_code == 202
    run4 = r4.json()
    assert run4["deduped"] is True and run4["id"] == run2["id"]

    # 如果 run2 也失败，同样要求应能新建
    _drain(run2["job_id"])
    assert c.get(f"/api/extract/runs/{run2['id']}").json()["status"] == "parse_failed"
    r5 = _submit(c, pid, doc["id"], instruction="重点抽场景与道具")
    assert r5.status_code == 202
    assert r5.json()["deduped"] is False and r5.json()["id"] not in (run1["id"], run2["id"], run3["id"])


class _OllamaExtractMock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def _json(self, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            self._json(200, {"models": [{"name": "qwen3:8b"}]})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        body = json.loads(raw.decode("utf-8"))
        self.server.calls.append(body)
        self._json(200, {
            "model": "qwen3:8b",
            "done": True,
            "message": {"role": "assistant", "content": self.server.reply},
            "eval_count": 40,
            "prompt_eval_count": 60,
        })


def test_本地Ollama走通文本抽取并启用JSON模式(
        as_role, provider_state, fresh_project, clean_queue, monkeypatch):
    import engines

    server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaExtractMock)
    server.reply = json.dumps(REPLY, ensure_ascii=False)
    server.calls = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with get_conn() as conn:
        saved_instances = [dict(r) for r in conn.execute("SELECT * FROM engine_instance WHERE engine_code = 'ollama'")]
        conn.execute("DELETE FROM engine_instance WHERE engine_code = 'ollama'")
        conn.execute(
            """INSERT INTO engine_instance(engine_code, display_name, connection_type, endpoint, enabled)
               VALUES ('ollama', '测试Ollama', 'local_http', ?, 1)""",
            (endpoint,),
        )
        conn.execute("UPDATE provider_config SET is_default = 0 WHERE capability = 'text'")
        conn.execute(
            """UPDATE provider_config
                  SET provider = 'ollama', model = 'qwen3:8b',
                      enabled = 1, is_default = 1
                WHERE capability = 'text' AND backend = 'local'"""
        )
    engines._cache.clear() if hasattr(engines, "_cache") else None
    try:
        doc, _data, pid = _make_doc(fresh_project)
        c = as_role("editor")
        opt_resp = c.get(f"/api/projects/{pid}/extract/options", params={"doc_id": doc["id"]})
        assert opt_resp.status_code == 200, opt_resp.text
        opt = opt_resp.json()
        assert opt["execution_mode"] == "local"
        assert opt["provider"] == "ollama"
        assert opt["unit_price_micros"] == 0
        assert opt["health_state"] == "ok"

        sub = c.post(f"/api/projects/{pid}/extract/runs", json={
            "project_id": pid,
            "doc_id": doc["id"],
            "instruction": "",
            "estimate": None,
            "user_confirmed_cloud": False,
        })
        assert sub.status_code == 202, sub.text
        run = sub.json()
        job = job_repo.get(run["job_id"])
        assert job["execution_mode"] == "local"
        assert job["cost_micros"] == 0
        _drain(run["job_id"])
        assert server.calls and server.calls[0].get("format") == "json"
        assert server.calls[0].get("think") is False
        view = c.get(f"/api/extract/runs/{run['id']}").json()
        assert view["status"] == "done" and view["counts"]["pending"] == 4
    finally:
        with get_conn() as conn:
            conn.execute("DELETE FROM engine_instance WHERE engine_code = 'ollama'")
            for row in saved_instances:
                conn.execute(
                    """INSERT INTO engine_instance(id, engine_code, display_name, connection_type, endpoint, shared_secret_env, enabled, note)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (row["id"], row["engine_code"], row["display_name"], row["connection_type"],
                     row["endpoint"], row["shared_secret_env"], row["enabled"], row["note"]),
                )
        engines._cache.clear() if hasattr(engines, "_cache") else None
        server.shutdown()
        server.server_close()


def test_AutoDL文本模型可正常提交文本抽取(
        as_role, provider_state, fresh_project, clean_queue, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    server.reply = json.dumps(REPLY, ensure_ascii=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("AUTODL_API_KEY", SECRET)
    monkeypatch.setenv("AUTODL_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with get_conn() as conn:
        conn.execute("UPDATE provider_config SET is_default = 0 WHERE capability = 'text'")
        conn.execute(
            """UPDATE provider_config
                  SET provider = 'autodl', model = 'Kimi-K3',
                      enabled = 1, is_default = 1, key_env = 'AUTODL_API_KEY'
                WHERE capability = 'text' AND backend = 'cloud'"""
        )
    try:
        doc, _data, pid = _make_doc(fresh_project)
        c = as_role("editor")
        opt = c.get(f"/api/projects/{pid}/extract/options", params={"doc_id": doc["id"]}).json()
        assert opt["provider"] == "autodl" and opt["model"] == "Kimi-K3"
        sub = c.post(f"/api/projects/{pid}/extract/runs", json={
            "project_id": pid,
            "doc_id": doc["id"],
            "instruction": "",
            "estimate": {
                "quantity": opt["estimated_quantity"],
                "unit": opt["unit"],
                "unit_price_micros": opt["unit_price_micros"],
                "currency": opt["currency"],
                "source": opt["source"],
            },
            "user_confirmed_cloud": True,
        })
        assert sub.status_code == 202, sub.text
        run = sub.json()
        _drain(run["job_id"])
        view = c.get(f"/api/extract/runs/{run['id']}").json()
        assert view["status"] == "done" and view["counts"]["pending"] == 4
    finally:
        server.shutdown()
        server.server_close()


# ---------- 按次选型：模型清单与 provider/model 覆盖 ----------

def test_options列出全部文本模型并标出默认(as_role, text_ai, fresh_project):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    resp = c.get(f"/api/projects/{pid}/extract/options", params={"doc_id": doc["id"]})
    assert resp.status_code == 200, resp.text
    models = resp.json()["available_models"]
    assert models, "available_models 不应为空"

    # 默认轨（deepseek/deepseek-flash）必须在列、唯一标默认、排最前
    defaults = [m for m in models if m["is_default"]]
    assert len(defaults) == 1
    card = defaults[0]
    assert card["provider"] == "deepseek" and card["model"] == "deepseek-flash"
    assert models[0]["is_default"] is True
    assert card["execution_mode"] == "cloud"
    assert card["unit"] == "million_token" and card["unit_price_micros"] == 8_000_000
    assert card["currency"] == "CNY" and card["health_state"] == "ok"
    assert card["provider_label"] and card["model_label"] and card["source"]

    # 本地 ollama 也在列：不计费，列表不代连服务（probe_service=False）
    local = next(m for m in models if m["provider"] == "ollama")
    assert local["model"] == "qwen3:8b" and local["execution_mode"] == "local"
    assert local["unit_price_micros"] == 0
    assert local["source"] == "本地模型（不产生云端费用）"
    assert local["is_default"] is False

    # 排序口径：默认最前，其次健康 ok，其余保持清单顺序（稳定排序）
    keys = [(not m["is_default"], m["health_state"] != "ok") for m in models]
    assert keys == sorted(keys)


def test_options按指定模型返回报价与健康(as_role, text_ai, fresh_project, monkeypatch):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    url = f"/api/projects/{pid}/extract/options"
    monkeypatch.setenv("AUTODL_API_KEY", SECRET)

    # 覆盖到另一家云端：报价与健康都按选中的那一档给
    resp = c.get(url, params={"doc_id": doc["id"], "provider": "autodl", "model": "Kimi-K3"})
    assert resp.status_code == 200, resp.text
    opt = resp.json()
    assert opt["provider"] == "autodl" and opt["model"] == "Kimi-K3"
    assert opt["execution_mode"] == "cloud"
    assert opt["unit"] == "million_token" and opt["unit_price_micros"] == 100_000_000
    assert opt["currency"] == "CNY" and opt["health_state"] == "ok"
    # 覆盖只影响本次报价：默认标记仍是默认轨，不被顺手改写
    defaults = [m for m in opt["available_models"] if m["is_default"]]
    assert len(defaults) == 1 and defaults[0]["provider"] == "deepseek"

    # 覆盖到本地模型：不计费
    resp = c.get(url, params={"doc_id": doc["id"], "provider": "ollama", "model": "qwen3:8b"})
    assert resp.status_code == 200, resp.text
    opt = resp.json()
    assert opt["execution_mode"] == "local" and opt["provider"] == "ollama"
    assert opt["model"] == "qwen3:8b" and opt["unit_price_micros"] == 0

    # 未登记的 provider／不在清单的模型／只给一半：都 422，不偷偷回落默认轨
    for params in ({"provider": "nope", "model": "x"},
                   {"provider": "deepseek", "model": "不存在的模型"},
                   {"provider": "deepseek"},
                   {"model": "deepseek-flash"}):
        r = c.get(url, params={"doc_id": doc["id"], **params})
        assert r.status_code == 422, (params, r.text)


def test_提交指定provider_model按所选模型计费落库(
        as_role, text_ai, fresh_project, clean_queue, monkeypatch):
    """默认轨是 deepseek，按次选 autodl/Kimi-K3：作业与账单都必须认选中的那一档。"""
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    monkeypatch.setenv("AUTODL_API_KEY", SECRET)
    monkeypatch.setenv("AUTODL_BASE_URL", f"http://127.0.0.1:{text_ai.server_address[1]}")

    opt = c.get(f"/api/projects/{pid}/extract/options",
                params={"doc_id": doc["id"], "provider": "autodl", "model": "Kimi-K3"}).json()
    sub = _submit(c, pid, doc["id"], provider="autodl", model="Kimi-K3",
                  estimate={"quantity": opt["estimated_quantity"], "unit": opt["unit"],
                            "unit_price_micros": opt["unit_price_micros"],
                            "currency": opt["currency"], "source": opt["source"]})
    assert sub.status_code == 202, sub.text
    run = sub.json()
    assert run["deduped"] is False and run["model_code"] == "Kimi-K3"

    job = job_repo.get(run["job_id"])
    assert job["provider_code"] == "autodl" and job["model_code"] == "Kimi-K3"
    assert job["execution_mode"] == "cloud"
    assert job["unit_price_micros"] == 100_000_000 and job["currency"] == "CNY"
    assert job["billable_status"] == "pending_reconciliation"

    # 真跑一遍：执行器按落库的 provider_code 找 autodl 的端点与密钥
    _drain(run["job_id"])
    view = c.get(f"/api/extract/runs/{run['id']}").json()
    assert view["status"] == "done" and view["counts"]["pending"] == 4


def test_提交只传provider或model之一报422且不落作业(as_role, text_ai, fresh_project):
    doc, _data, pid = _make_doc(fresh_project)
    c = as_role("editor")
    with get_conn() as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    for extra in ({"provider": "deepseek"}, {"model": "deepseek-flash"}):
        r = _submit(c, pid, doc["id"], **extra)
        assert r.status_code == 422, r.text
        assert "同时" in r.text
    with get_conn() as conn:
        after = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    assert after == before, "参数不成对时不该留下任何计费作业"
