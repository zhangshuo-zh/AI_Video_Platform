"""W11：文档 AI 操作。纯文本规则 + 一条真 Job 的完整闭环。

三层各自回答一个问题：
- `docai` 单测：六种操作的提示词与范围、三种写回语义、diff——不碰库、不花钱。
- 接口/服务测：提交时冻结了什么、预览是否只给能用的结果、应用是否复用
  `save_content` 的冲突/锁/Git 三道关。
- 失败分支：模型 401、文档在这一期间被改、锁在别人手里——**原文一个字都不能动**。

供应商仍然打本地假 HTTP（与 test_cloud 同一套思路），真实 DeepSeek 的
一次润色闭环记在 `盘点/W11_DOC_AI.md`，不塞进 pytest。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import docai
import gitrepo
import services
import worker
from db import get_conn
from models import ASSET_KINDS
from repositories.content import assets, episodes, shots
from repositories.knowledge import knowledge
from repositories.documents import documents as docs
from repositories.jobs import jobs as job_repo
from services.doc_ai import CONTEXT_ASSETS_MAX_CHARS, build_doc_ai_context
from workspace import path_of

SECRET = "sk-w11-test-secret"


class _Chat(BaseHTTPRequestHandler):
    """只做 /chat/completions。回包内容由 server.reply 决定，状态码由 server.status。"""

    def log_message(self, *args):
        return

    def _json(self, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        self.server.calls.append(body)
        if self.headers.get("Authorization") != f"Bearer {SECRET}":
            self._json(401, {"error": {"message": "bad key " + SECRET,
                                       "code": "invalid_api_key"}})
            return
        if self.server.status != 200:
            self._json(self.server.status,
                       {"error": {"message": "mock 失败 " + SECRET,
                                  "code": "rate_limit"}})
            return
        self._json(200, {
            "id": "chatcmpl-docai-1",
            "model": "deepseek-flash",
            "choices": [{"message": {"content": self.server.reply},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8,
                      "total_tokens": 28},
        })


@pytest.fixture
def text_route(monkeypatch, provider_state):
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    with get_conn() as conn:
        conn.execute("UPDATE provider_config SET is_default = 0 WHERE capability = 'text'")
        conn.execute(
            """UPDATE provider_config
                  SET provider = 'deepseek', model = 'deepseek-flash',
                      enabled = 1, is_default = 1, key_env = 'DEEPSEEK_API_KEY'
                WHERE capability = 'text' AND backend = 'cloud'""")


@pytest.fixture
def text_ai(monkeypatch, text_route):
    """把文本默认轨切到 deepseek 云端，并给一个本地假接口。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    server.reply = "润色后的第二段。"
    server.status = 200
    server.calls = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setenv("DEEPSEEK_BASE_URL",
                       f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


BASE_TEXT = "第一段，已经很好。\n第二段要润色。\n"


def _make_doc(fresh_project, content=BASE_TEXT, title="W11 文档", kind="novel"):
    pid = fresh_project("editor")
    made = services.create_document(pid, None, kind, title, content, "测试账号")
    return made["row"], services.read_content(made["row"])


def _estimate(**extra):
    data = {"quantity": 0.006, "unit": "million_token",
            "unit_price_micros": 8_000_000, "currency": "CNY",
            "source": "测试价"}
    data.update(extra)
    return data


def _submit(client, doc_id, content, operation="polish", start=None, end=None,
            scope="selection", instruction="", **extra):
    text = content["content"]
    if scope == "document" or operation in ("draft", "continue"):
        start, end = 0, 0
    else:
        if start is None:
            start = text.index("第二段")
        if end is None:
            end = start + len("第二段要润色。")
    body = {"operation": operation, "instruction": instruction,
            "scope": scope, "start": start, "end": end,
            "selection_text": text[start:end],
            "estimate": _estimate(**extra), "user_confirmed_cloud": True}
    return client.post(f"/api/documents/{doc_id}/ai-jobs", json=body)


def _drain():
    """跑掉队列里那一条（假接口的 env 已由 text_ai 夹具注入本进程）。"""
    return worker.run_once("w11-test-worker")


# ---------- docai 纯文本规则 ----------

def test_六种操作的落点写死():
    assert set(docai.OPERATIONS) == {
        "draft", "expand", "continue", "polish", "scriptify", "prompt"}
    assert docai.OPERATIONS["continue"]["base_apply"] == "append"
    assert docai.OPERATIONS["draft"]["base_apply"] == "replace_document"
    # 起草与续写永远处理全文，前端传 selection 也不会生效
    part = docai.resolve_scope("甲乙丙", "continue", "selection", 0, 1, "甲")
    assert part["scope"] == "document" and part["apply_mode"] == "append"


def test_选区偏移不对时按唯一次文字找回():
    content = "前面\n目标句子\n后面"
    part = docai.resolve_scope(content, "polish", "selection", 0, 2, "目标句子")
    assert (part["start"], part["end"]) == (3, 7)
    assert part["apply_mode"] == "replace_selection"


def test_选区文字出现两次就拒():
    with pytest.raises(docai.DocAiInvalid):
        docai.resolve_scope("同一句。同一句。", "polish", "selection", 0, 3, "同一句。")


def test_选区空白与超限都拒():
    with pytest.raises(docai.DocAiInvalid):
        docai.resolve_scope("abc", "polish", "selection", 0, 0, "  ")
    with pytest.raises(docai.DocAiInvalid):
        docai.resolve_scope("x" * (docai.MAX_INPUT_CHARS + 1), "polish",
                            "document", 0, 0)


def test_提示词按操作不同且要求只输出结果():
    content = "他推开门。"
    polish, params = docai.build_prompt("polish", "第一章", content, content, "")
    script, _ = docai.build_prompt("scriptify", "第一章", content, content, "")
    assert "润色" in polish and "只输出润色后的段落" in polish
    assert "剧本" in script and "场景" in script
    assert "只输出结果本身" in polish
    assert params["max_tokens"] == 4096 and params["thinking"] is False
    # 附加要求会进提示词，但不改变原文段落
    extra, _ = docai.build_prompt("expand", "第一章", content, content, "多写气味")
    assert "多写气味" in extra and content in extra


def test_三种写回语义():
    assert docai.apply_text("旧", "新", "replace_document") == "新"
    assert docai.apply_text("甲\n乙", "丙", "append") == "甲\n乙\n\n丙"
    assert docai.apply_text("甲乙丙", "X", "replace_selection", 1, 2) == "甲X丙"
    with pytest.raises(docai.DocAiInvalid):
        docai.apply_text("甲", "  ", "replace_document")
    with pytest.raises(docai.DocAiInvalid):
        docai.apply_text("甲", "X", "replace_selection", 0, 9)


def test_估算向上取且_diff_有增删行():
    assert docai.estimate_quantity(100, 4096) == 0.005
    assert docai.estimate_quantity(0, 1) == 0.001
    diff = docai.diff_text("第一段。\n旧句。\n", "第一段。\n新句。\n")
    assert "-旧句。" in diff and "+新句。" in diff


# ---------- 接口：计价、提交与预览 ----------

def test_计价回清单单价与预计用量(as_role, text_ai, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    start = content["content"].index("第二段")
    resp = client.get(f"/api/documents/{row['id']}/ai-options",
                      params={"operation": "polish", "scope": "selection",
                              "start": start, "end": start + 7,
                              "selection_text": "第二段要润色。"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider"] == "deepseek" and data["model"] == "deepseek-flash"
    assert data["unit"] == "million_token"
    assert data["unit_price_micros"] == 8_000_000
    assert data["chars"] == 7
    assert data["estimated_quantity"] == docai.estimate_quantity(7, 4096)
    assert data["health_state"] == "ok"


def test_提交冻结提示词与版本_且正文此刻不动(as_role, text_ai, clean_queue,
                                          fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    resp = _submit(client, row["id"], content)
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    job = job_repo.get(job_id)
    assert job["status"] == "queued"
    assert job["kind"] == "text" and job["execution_mode"] == "cloud"
    assert job["provider_code"] == "deepseek"
    assert "第二段要润色。" in job["prompt_snapshot"]
    refs = json.loads(job["input_refs_json"])
    assert refs[0]["doc_id"] == row["id"]
    assert refs[0]["operation"] == "polish"
    assert refs[0]["base_version"] == content["version"]
    assert refs[0]["apply_mode"] == "replace_selection"
    assert job["cost_micros"] > 0 and job["billable_status"] == "pending_reconciliation"
    # 提交只落 Job：正文与版本一个字节都没变
    assert services.read_content(row)["version"] == content["version"]
    assert services.read_content(row)["content"] == content["content"]


def test_没勾确认或价格不符都拒(as_role, text_ai, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    bad = {"operation": "polish", "scope": "selection",
           "start": content["content"].index("第二段"),
           "end": content["content"].index("第二段") + 7,
           "selection_text": "第二段要润色。",
           "estimate": _estimate(), "user_confirmed_cloud": False}
    assert client.post(f"/api/documents/{row['id']}/ai-jobs",
                       json=bad).status_code == 422
    bad["user_confirmed_cloud"] = True
    bad["estimate"] = _estimate(unit_price_micros=1)
    assert client.post(f"/api/documents/{row['id']}/ai-jobs",
                       json=bad).status_code == 422


def test_密钥缺失时不建作业(as_role, text_ai, monkeypatch, fresh_project):
    row, content = _make_doc(fresh_project)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client = as_role("editor")
    with get_conn() as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    resp = _submit(client, row["id"], content)
    assert resp.status_code == 422
    assert "不可用" in resp.json()["detail"]
    with get_conn() as conn:
        after = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    assert after == before


# ---------- 完整闭环：润色 → diff → 应用 → Git ----------

def test_润色选区_预览_diff_应用_git提交(as_role, text_ai, clean_queue,
                                        fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    job_id = _submit(client, row["id"], content).json()["job_id"]
    assert _drain() == job_id

    done = job_repo.get(job_id)
    assert done["status"] == "succeeded", done["error_message"]
    assert done["provider_request_id"] == "chatcmpl-docai-1"
    assert json.loads(done["resources_json"])["provider"]["usage"]["total_tokens"] == 28

    preview = client.get(f"/api/documents/{row['id']}/ai-jobs/{job_id}")
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["status"] == "succeeded" and data["can_apply"] is True
    assert data["conflict"] is False
    assert "-第二段要润色。" in data["diff"]
    assert "+润色后的第二段。" in data["diff"]
    assert data["content"] == "润色后的第二段。"
    # 预览阶段仍然没动正文
    assert services.read_content(row)["version"] == content["version"]

    applied = client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply")
    assert applied.status_code == 200, applied.text
    out = applied.json()
    assert out["changed"] is True and out["job_id"] == job_id
    assert out["operation"] == "polish" and out["operation_label"] == "润色"

    after = services.read_content(row)
    assert after["version"] == out["version"]
    assert after["version"] != content["version"]
    assert after["content"] == "第一段，已经很好。\n润色后的第二段。\n"

    hist = gitrepo.history(row["rel_path"])
    assert hist[0]["commit"] == out["git_commit"]
    assert hist[0]["subject"] == f"AI 润色：W11 文档（作业 #{job_id}）"

    # 再应用一次：基线已经变了，必须当冲突拒掉，而不是把同一段再拼一遍
    again = client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply")
    assert again.status_code == 409
    assert services.read_content(row)["content"] == after["content"]


def test_续写追加到文末(as_role, text_ai, clean_queue, fresh_project):
    text_ai.reply = "他弯腰捡起一块干木头。"
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    job_id = _submit(client, row["id"], content, operation="continue",
                     scope="document").json()["job_id"]
    assert _drain() == job_id
    assert client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply").status_code == 200
    after = services.read_content(row)["content"]
    assert after == BASE_TEXT.rstrip() + "\n\n他弯腰捡起一块干木头。\n"


def test_空文档可以起草(as_role, text_ai, clean_queue, fresh_project):
    text_ai.reply = "第一章的开头。"
    row, content = _make_doc(fresh_project, content="", title="空稿")
    assert content["content"] == ""
    client = as_role("editor")
    job_id = _submit(client, row["id"], content, operation="draft",
                     scope="document").json()["job_id"]
    assert _drain() == job_id
    assert client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply").status_code == 200
    assert services.read_content(row)["content"] == "第一章的开头。\n"


# ---------- 失败与冲突：原文一个字都不能动 ----------

def test_模型失败时作业失败且原文不动(as_role, text_ai, clean_queue, fresh_project):
    text_ai.status = 429
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    job_id = _submit(client, row["id"], content).json()["job_id"]
    assert _drain() == job_id
    done = job_repo.get(job_id)
    assert done["status"] == "failed"
    assert done["error_code"] == "provider_rate_limit"
    assert SECRET not in (done["error_message"] or "")

    preview = client.get(f"/api/documents/{row['id']}/ai-jobs/{job_id}").json()
    assert preview["can_apply"] is False and preview["diff"] == ""
    assert preview["error_code"] == "provider_rate_limit"
    assert client.post(
        f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply").status_code == 422
    assert services.read_content(row)["version"] == content["version"]
    assert services.read_content(row)["content"] == content["content"]


def test_运行期间文档被改过就拒绝(as_role, text_ai, clean_queue, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    job_id = _submit(client, row["id"], content).json()["job_id"]
    assert _drain() == job_id

    # 另一个编辑器抢在前面保存了一份新正文
    other = "第一段，已经很好。\n第二段被别人改过了。\n"
    services.save_content(row, other, content["version"], "别人",
                          as_role.id("admin"), 15)

    preview = client.get(f"/api/documents/{row['id']}/ai-jobs/{job_id}").json()
    assert preview["conflict"] is True and preview["can_apply"] is False
    assert preview["diff"] == "" and preview["current_version"] != preview["base_version"]

    applied = client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply")
    assert applied.status_code == 409
    assert services.read_content(row)["content"] == other


def test_锁在别人手里时应用被挡(as_role, text_ai, clean_queue, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    job_id = _submit(client, row["id"], content).json()["job_id"]
    assert _drain() == job_id
    docs.acquire_lock(row["id"], as_role.id("admin"), 15)
    resp = client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply")
    assert resp.status_code == 423
    assert services.read_content(row)["version"] == content["version"]


def test_作业未成功不能应用也不跨文档(as_role, text_ai, clean_queue,
                                   fresh_project):
    row, content = _make_doc(fresh_project)
    # 同一项目下的另一份：不是"另一个项目看不见"，而是"这条作业不长在这份上"
    other_row = services.create_document(
        row["project_id"], None, "novel", "同一项目的另一份", "另一段。", "测试账号")["row"]
    client = as_role("editor")
    job_id = _submit(client, row["id"], content).json()["job_id"]
    # 还没跑
    assert client.post(
        f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply").status_code == 422
    # 拿到别的文档下面去问：404，不透露这条作业属于谁
    assert client.get(
        f"/api/documents/{other_row['id']}/ai-jobs/{job_id}").status_code == 404
    assert client.get(f"/api/documents/{row['id']}/ai-jobs/999999").status_code == 404


def test_选中文字找不到就拒(as_role, text_ai, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    body = {"operation": "polish", "scope": "selection", "start": 0, "end": 3,
            "selection_text": "不存在的句子", "estimate": _estimate(),
            "user_confirmed_cloud": True}
    resp = client.post(f"/api/documents/{row['id']}/ai-jobs", json=body)
    assert resp.status_code == 422
    assert "不在当前正文里" in resp.json()["detail"]


def test_报价必须随带估算口径(as_role, text_ai, fresh_project):
    """两份报价都要说明"这个数字是估算"（2026-11-10 裁定，F11）。

    为什么这条值得单独立：`estimate_quantity` 把「输入字数 + 输出上限」
    直接当 token 数用（`docai.py` 里那个函数），而界面写的是「预计费用 ¥0.xx」。
    一个精确到分位的数字很容易被当成"就是这么多"，实际结算按供应商回执的
    `usage` 走，两者会差。口径由**服务端下发**而不是前端写死：
    它跟算法是一体的，算法改了文案得跟着改。

    判据三条（缺一条都会让界面重新开始说半句话）：
      A `estimate_kind` 必须是 `approximate`（不是 exact 就不能写得像精确值）；
      B `estimate_note` 不能是空字符串——空就等于"没说"；
      C 两处报价口径必须一致，否则同一个用户在两个弹窗里看到两种可信度。
    """
    row, content = _make_doc(fresh_project)
    client = as_role("editor")

    r1 = client.get(f"/api/documents/{row['id']}/ai-options",
                    params={"operation": "polish", "scope": "document"})
    assert r1.status_code == 200, r1.text
    o1 = r1.json()

    r2 = client.get(f"/api/projects/{row['project_id']}/extract/options",
                    params={"doc_id": row["id"]})
    assert r2.status_code == 200, r2.text
    o2 = r2.json()

    for name, o in (("文档 AI 报价", o1), ("文本抽取报价", o2)):
        assert o.get("estimate_kind") == docai.ESTIMATE_KIND, (
            f"{name} 的 estimate_kind 不对：{o.get('estimate_kind')!r}")
        assert o.get("estimate_note"), (
            f"{name} 没下发 estimate_note —— 界面上「预计费用 ¥0.xx」"
            f"就变成了一句没有限定的断言")
    assert o1["estimate_note"] == o2["estimate_note"], (
        "两处报价的估算口径不一致，同一用户在两个弹窗里会看到两种可信度")


def test_gemini_可走通文档AI路由与计价报价(
        as_role, provider_state, fresh_project, monkeypatch):
    """text 能力切到 Gemini 后，文档 AI 路由与报价接口都能正常返回 USD 0 元口径。"""
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyDocAiTestKey1234567890")
    with get_conn() as conn:
        conn.execute(
            "UPDATE provider_config SET is_default = 0 "
            "WHERE capability = 'text' AND backend = 'local'"
        )
        conn.execute(
            """UPDATE provider_config
                  SET provider = 'gemini',
                      model = 'gemini-3-flash-preview',
                      enabled = 1,
                      is_default = 1,
                      key_env = 'GEMINI_API_KEY'
                WHERE capability = 'text' AND backend = 'cloud'"""
        )

    row, _ = _make_doc(fresh_project)
    client = as_role("editor")
    r = client.get(f"/api/documents/{row['id']}/ai-options",
                   params={"operation": "polish", "scope": "document"})
    assert r.status_code == 200, r.text
    opt = r.json()
    assert opt["provider"] == "gemini"
    assert opt["model"] == "gemini-3-flash-preview"
    assert opt["unit"] == "million_token"
    assert opt["currency"] == "USD"
    assert opt["unit_price_micros"] == 3_750_000
    assert opt["health_state"] == "ok"


class _OllamaMock(BaseHTTPRequestHandler):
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
            "eval_count": 12,
            "prompt_eval_count": 20,
        })


@pytest.fixture
def local_ollama_ai(monkeypatch, provider_state):
    import engines

    server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaMock)
    server.reply = "本地模型润色后的第二段。"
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
        yield server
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


def test_本地Ollama走通文档AI路由与闭环(
        as_role, local_ollama_ai, clean_queue, fresh_project):
    row, content = _make_doc(fresh_project)
    client = as_role("editor")
    opt_resp = client.get(f"/api/documents/{row['id']}/ai-options",
                          params={"operation": "polish", "scope": "document"})
    assert opt_resp.status_code == 200, opt_resp.text
    opt = opt_resp.json()
    assert opt["execution_mode"] == "local"
    assert opt["provider"] == "ollama"
    assert opt["model"] == "qwen3:8b"
    assert opt["unit_price_micros"] == 0
    assert opt["health_state"] == "ok"

    sub_resp = client.post(f"/api/documents/{row['id']}/ai-jobs", json={
        "operation": "polish",
        "instruction": "",
        "scope": "document",
        "start": 0,
        "end": 0,
        "selection_text": "",
        "estimate": None,
        "user_confirmed_cloud": False,
    })
    assert sub_resp.status_code == 202, sub_resp.text
    job_id = sub_resp.json()["job_id"]
    job = job_repo.get(job_id)
    assert job["execution_mode"] == "local"
    assert job["cost_micros"] == 0
    assert job["billable_status"] == "not_billable"
    assert json.loads(job["params_json"]).get("think") is False

    assert _drain() == job_id
    done = job_repo.get(job_id)
    assert done["status"] == "succeeded", done["error_message"]
    assert local_ollama_ai.calls and local_ollama_ai.calls[0]["think"] is False

    applied = client.post(f"/api/documents/{row['id']}/ai-jobs/{job_id}/apply")
    assert applied.status_code == 200, applied.text
    assert services.read_content(row)["content"] == "本地模型润色后的第二段。\n"


def test_AutoDL文本模型不再因thinking参数报422(
        as_role, provider_state, clean_queue, fresh_project, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    server.reply = "AutoDL 润色结果。"
    server.status = 200
    server.calls = []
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
                  SET provider = 'autodl', model = 'DeepSeek-V4.1-Flash',
                      enabled = 1, is_default = 1, key_env = 'AUTODL_API_KEY'
                WHERE capability = 'text' AND backend = 'cloud'"""
        )
    try:
        row, content = _make_doc(fresh_project)
        client = as_role("editor")
        opt = client.get(f"/api/documents/{row['id']}/ai-options",
                         params={"operation": "polish", "scope": "document"}).json()
        assert opt["provider"] == "autodl" and opt["model"] == "DeepSeek-V4.1-Flash"
        sub = client.post(f"/api/documents/{row['id']}/ai-jobs", json={
            "operation": "polish", "instruction": "", "scope": "document",
            "start": 0, "end": 0, "selection_text": "",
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
        job_id = sub.json()["job_id"]
        job = job_repo.get(job_id)
        assert "thinking" not in json.loads(job["params_json"])
        assert _drain() == job_id
        assert job_repo.get(job_id)["status"] == "succeeded"
    finally:
        server.shutdown()
        server.server_close()


def test_剧本化另存为新剧本_保留原小说并继承分集(
        as_role, text_ai, clean_queue, fresh_project):
    pid = fresh_project("editor")
    ep = episodes.create(pid, "第一集")
    novel = services.create_document(pid, ep["id"], "novel", "第一章", BASE_TEXT, "测试账号")["row"]
    content = services.read_content(novel)
    client = as_role("editor")

    text_ai.reply = "【场景：夜街】\n掌灯人缓缓举起灯笼。"
    job_id = _submit(client, novel["id"], content, operation="scriptify",
                     scope="document").json()["job_id"]
    assert _drain() == job_id

    # 即使原小说中途有新改动，仍可把剧本化结果另存为新剧本，原地覆盖则依然 409
    services.save_content(novel, BASE_TEXT + "新增段落。\n", content["version"],
                          "测试账号", as_role.id("editor"))
    preview = client.get(f"/api/documents/{novel['id']}/ai-jobs/{job_id}").json()
    assert preview["conflict"] is True and preview["can_apply"] is False
    assert preview["content"] == "【场景：夜街】\n掌灯人缓缓举起灯笼。"
    assert client.post(f"/api/documents/{novel['id']}/ai-jobs/{job_id}/apply").status_code == 409

    saved_as = client.post(
        f"/api/documents/{novel['id']}/ai-jobs/{job_id}/apply",
        json={"mode": "save_as_script", "title": "第一章（精修剧本）"},
    )
    assert saved_as.status_code == 200, saved_as.text
    out = saved_as.json()
    assert out["apply_target"] == "save_as_script"
    assert out["created_doc_kind"] == "script"
    assert out["created_doc_title"] == "第一章（精修剧本）"
    new_doc = docs.get(out["created_doc_id"])
    assert new_doc is not None
    assert new_doc["episode_id"] == ep["id"]
    assert services.read_content(new_doc)["content"] == "【场景：夜街】\n掌灯人缓缓举起灯笼。\n"
    # 原小说内容不受影响
    assert "新增段落" in services.read_content(novel)["content"]

    # 非 scriptify 操作禁止另存为新剧本
    text_ai.reply = "润色一段"
    content2 = services.read_content(novel)
    polish_id = _submit(client, novel["id"], content2, operation="polish",
                        scope="document").json()["job_id"]
    assert _drain() == polish_id
    bad = client.post(
        f"/api/documents/{novel['id']}/ai-jobs/{polish_id}/apply",
        json={"mode": "save_as_script"},
    )
    assert bad.status_code == 422



def test_资产引用顺序与默认画风计入报价(as_role, text_route, fresh_project, request):
    pid = fresh_project()
    ep = episodes.create(pid, "第一集")
    row = services.create_document(pid, ep["id"], "novel", "当前稿", BASE_TEXT, "测试")["row"]
    for name in ("本集主角", "公共道具"):
        asset = assets.create(None, "prop", name, "古铜色", "保持铜绿", ["旧物"])
        request.addfinalizer(lambda aid=asset["id"]: assets.delete(aid))
        if name == "本集主角":
            shots.create(ep["id"], "特写", "", 3, [asset["id"]])
    assets.create(pid, "scene", "本项目街景", "街" * 1100, "")
    for default, name in ((True, "默认画风"), (False, "备选画风")):
        knowledge.create_affix(project_id=pid, name=name, category="general",
                               positive="水墨", negative="霓虹", is_default=default,
                               sort_order=0, created_by=None)

    ctx = build_doc_ai_context(row, operation="prompt", include_assets=True)
    text = ctx["text"]
    assert text.index("本集主角") < text.index("本项目街景") < text.index("公共道具")
    assert "- [道具] 本集主角（别名：旧物）：古铜色 / 保持铜绿" in text
    assert "【项目默认画风词缀】" in text and "正向：水墨 / 负向：霓虹" in text
    assert ctx["affix_count"] == 1 and "备选画风" not in text
    assert ctx["asset_count"] >= 3
    assert "【项目默认画风词缀】" not in build_doc_ai_context(row, include_assets=True)["text"]

    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    plain = client.get(path + "/ai-options", params={"operation": "prompt"}).json()
    assert plain["context_chars"] == 0 and plain["context_summary"] == ""
    opt = client.get(path + "/ai-options", params={"operation": "prompt", "include_assets": True}).json()
    assert opt["chars"] == len(BASE_TEXT) and opt["context_chars"] == len(text)
    assert opt["context_summary"] == ctx["summary"]
    assert opt["estimated_quantity"] == docai.estimate_quantity(len(BASE_TEXT) + len(text), 2048)
    assert opt["estimated_quantity"] > plain["estimated_quantity"]
    job = client.post(path + "/ai-jobs", json={
        "operation": "prompt", "include_assets": True, "user_confirmed_cloud": True,
        "estimate": _estimate(quantity=opt["estimated_quantity"])})
    assert job.status_code == 202, job.text
    saved = job_repo.get(job.json()["job_id"])
    assert text in saved["prompt_snapshot"]
    assert json.loads(saved["input_refs_json"])[0]["include_assets"] is True


def test_参考文档截取方向与作业快照(as_role, text_route, fresh_project):
    pid = fresh_project()
    prev = episodes.create(pid, "上集")
    curr = episodes.create(pid, "本集")
    row = services.create_document(pid, curr["id"], "novel", "本集稿", BASE_TEXT, "测试")["row"]
    ids = [services.create_document(pid, ep, "novel", title, body, "测试")["row"]["id"]
           for ep, title, body in (
               (None, "总纲", "世界起源" + "甲" * 3100 + "总纲末尾"),
               (prev["id"], "上一集", "上集开场" + "乙" * 3100 + "上集结尾"))]
    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    opt = client.get(path + "/ai-options", params={"operation": "continue", "ref_doc_ids": ids}).json()
    job = client.post(path + "/ai-jobs", json={
        "operation": "continue", "ref_doc_ids": ids, "user_confirmed_cloud": True,
        "estimate": _estimate(quantity=opt["estimated_quantity"])})
    assert job.status_code == 202, job.text
    saved = job_repo.get(job.json()["job_id"])
    prompt = saved["prompt_snapshot"]
    context = prompt.split("<reference_context>\n")[1].split("\n</reference_context>")[0]
    assert context.count("甲") == 3000 - len("世界起源")
    assert context.index("世界起源") < context.index("……（后文省略）")
    assert context.index("……（后文省略）") < context.index("……（前文省略）") < context.index("上集结尾")
    assert "总纲末尾" not in context and "上集开场" not in context
    assert "严禁把参考设定或前情内容直接照抄或复述进输出正文" in prompt
    audit = json.loads(saved["input_refs_json"])[0]
    assert audit["ref_doc_ids"] == ids and audit["include_assets"] is False
    assert audit["context_chars"] == opt["context_chars"] == len(context)
    assert "2 篇参考文档" in opt["context_summary"]
    assert build_doc_ai_context(row, ref_doc_ids=[*ids, ids[0]])["ref_doc_ids"] == ids

    assets.create(pid, "scene", "巨型场景", "山" * 7000, "")
    ctx = build_doc_ai_context(row, include_assets=True, ref_doc_ids=ids)
    assert ctx["chars"] == len(ctx["text"]) == 6000
    assert 0 < ctx["text"].count("山") < 2500
    assert "世界起源" in ctx["text"] and ctx["text"].endswith("上集结尾")


def test_两个入口拒绝跨项目不存在自身与过量引用(as_role, fresh_project):
    row, _ = _make_doc(fresh_project)
    foreign = services.create_document(fresh_project("outsider"), None, "novel", "私稿", "秘密", "测试")["row"]
    path = f"/api/documents/{row['id']}"
    client = as_role("editor")
    for ids, status in (([foreign["id"]], 404), ([2**63], 404), ([-1], 404), ([row["id"]], 422), ([1, 2, 3], 422)):
        data = {"operation": "polish", "ref_doc_ids": ids}
        for resp in (client.get(path + "/ai-options", params=data),
                     client.post(path + "/ai-jobs", json=data)):
            assert resp.status_code == status, resp.text
            if status == 404:
                assert resp.json()["detail"] == "参考文档不存在"


def test_参考正文缺失时指明需要修复的文档(as_role, fresh_project):
    row, _ = _make_doc(fresh_project)
    ref = services.create_document(row["project_id"], None, "novel", "缺失的总纲", "原文", "测试")["row"]
    path_of(ref["rel_path"]).unlink()
    resp = as_role("editor").get(f"/api/documents/{row['id']}/ai-options",
                                 params={"operation": "polish", "ref_doc_ids": [ref["id"]]})
    assert resp.status_code == 409
    assert "无法读取参考文档《缺失的总纲》" in resp.json()["detail"]


# ---------- 按次选型：模型仓库清单、资产总数与 provider/model 覆盖 ----------

def test_options返回模型仓库与资产总数(as_role, text_ai, fresh_project, request):
    """asset_count 无论勾不勾 include_assets 都返回；available_models 标出唯一默认轨。"""
    row, _ = _make_doc(fresh_project)
    client = as_role("editor")
    path = f"/api/documents/{row['id']}/ai-options"

    # 新项目还没有资产：0 也要如实返回，而不是只在勾选后才给
    for include in (False, True):
        resp = client.get(path, params={"operation": "polish", "include_assets": include})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["asset_count"] == 0
        models = data["available_models"]
        assert models, "available_models 不应为空"
        defaults = [m for m in models if m["is_default"]]
        assert len(defaults) == 1
        assert defaults[0]["provider"] == "deepseek" and defaults[0]["model"] == "deepseek-flash"
        assert models[0]["is_default"] is True

    # 有资产：自有＋全局都算可见总数；不勾 include_assets 也照样返回
    assets.create(row["project_id"], "scene", "本项目街景", "街", "")
    shared = assets.create(None, "prop", "公共道具", "古铜色", "")
    request.addfinalizer(lambda: assets.delete(shared["id"]))
    for include in (False, True):
        resp = client.get(path, params={"operation": "polish", "include_assets": include})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["asset_count"] == 2
        assert data["asset_count"] == len(assets.list_visible(row["project_id"]))
    # 勾选与不勾选的差别只在上下文，不在总数
    plain = client.get(path, params={"operation": "polish"}).json()
    opt = client.get(path, params={"operation": "polish", "include_assets": True}).json()
    assert plain["context_chars"] == 0 and opt["context_chars"] > 0
    assert plain["asset_count"] == opt["asset_count"] == 2


def test_options按仓库选卡返回对应报价(as_role, text_ai, fresh_project, monkeypatch):
    """从 available_models 里挑一张非默认卡，报价就按那一档给，默认标记不被改写。"""
    row, _ = _make_doc(fresh_project)
    client = as_role("editor")
    path = f"/api/documents/{row['id']}/ai-options"
    monkeypatch.setenv("AUTODL_API_KEY", SECRET)

    base = client.get(path, params={"operation": "polish"}).json()
    card = next(m for m in base["available_models"]
                if m["provider"] == "autodl" and m["model"] == "Kimi-K3")
    assert card["is_default"] is False

    resp = client.get(path, params={"operation": "polish",
                                    "provider": card["provider"], "model": card["model"]})
    assert resp.status_code == 200, resp.text
    opt = resp.json()
    assert opt["provider"] == "autodl" and opt["model"] == "Kimi-K3"
    assert opt["execution_mode"] == "cloud"
    assert opt["unit"] == card["unit"] == "million_token"
    assert opt["unit_price_micros"] == card["unit_price_micros"] == 100_000_000
    assert opt["currency"] == card["currency"] == "CNY"
    assert opt["health_state"] == "ok"
    # 覆盖只影响本次报价：默认标记仍是默认轨，不被顺手改写
    defaults = [m for m in opt["available_models"] if m["is_default"]]
    assert len(defaults) == 1 and defaults[0]["provider"] == "deepseek"


def test_只给半边provider或model两个入口都拒(as_role, text_ai, fresh_project):
    row, _ = _make_doc(fresh_project)
    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    with get_conn() as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    for half in ({"provider": "deepseek"}, {"model": "deepseek-flash"}):
        resp = client.get(path + "/ai-options", params={"operation": "polish", **half})
        assert resp.status_code == 422, resp.text
        assert "同时提供" in resp.json()["detail"]
        resp = client.post(path + "/ai-jobs", json={
            "operation": "polish", "scope": "document",
            "estimate": _estimate(), "user_confirmed_cloud": True, **half})
        assert resp.status_code == 422, resp.text
        assert "同时提供" in resp.json()["detail"]
    # 半边参数不建作业：失败一次请求都没发出去，不该留账单
    with get_conn() as conn:
        after = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    assert after == before


def test_提交指定provider_model作业按所选模型落库(
        as_role, text_ai, fresh_project, clean_queue, monkeypatch):
    """默认轨是 deepseek，按次选 autodl/Kimi-K3：作业、计价与参数都认选中的那一档。"""
    row, _ = _make_doc(fresh_project)
    client = as_role("editor")
    monkeypatch.setenv("AUTODL_API_KEY", SECRET)
    monkeypatch.setenv("AUTODL_BASE_URL", f"http://127.0.0.1:{text_ai.server_address[1]}")

    opt = client.get(f"/api/documents/{row['id']}/ai-options",
                     params={"operation": "polish", "provider": "autodl",
                             "model": "Kimi-K3"}).json()
    resp = client.post(f"/api/documents/{row['id']}/ai-jobs", json={
        "operation": "polish", "scope": "document",
        "provider": "autodl", "model": "Kimi-K3",
        "estimate": {"quantity": opt["estimated_quantity"], "unit": opt["unit"],
                     "unit_price_micros": opt["unit_price_micros"],
                     "currency": opt["currency"], "source": opt["source"]},
        "user_confirmed_cloud": True,
    })
    assert resp.status_code == 202, resp.text
    assert resp.json()["provider_code"] == "autodl"
    assert resp.json()["model_code"] == "Kimi-K3"
    job = job_repo.get(resp.json()["job_id"])
    assert job["provider_code"] == "autodl" and job["model_code"] == "Kimi-K3"
    assert job["execution_mode"] == "cloud"
    assert job["unit_price_micros"] == 100_000_000 and job["currency"] == "CNY"
    # AutoDL 的参数白名单没有 thinking：适配不能把不支持的开关塞进去
    assert "thinking" not in json.loads(job["params_json"])

    # 真跑一遍：执行器按落库的 provider_code 找 autodl 的端点与密钥
    assert _drain() == job["id"]
    assert job_repo.get(job["id"])["status"] == "succeeded"


# ---------- 精细点选：按具体资产勾选带入（asset_ids / asset_filter） ----------

def test_options返回精细点选清单与默认画风数(as_role, text_route, fresh_project, request):
    """available_assets 按本集已关联优先、本项目自有优先排序；default_affix_count 只数启用的默认画风。"""
    pid = fresh_project()
    ep = episodes.create(pid, "第一集")
    row = services.create_document(pid, ep["id"], "novel", "当前稿", BASE_TEXT, "测试")["row"]
    shared = assets.create(None, "prop", "公共道具", "古铜色", "")
    request.addfinalizer(lambda: assets.delete(shared["id"]))
    own = assets.create(pid, "scene", "本项目街景", "青砖长街", "")
    linked_asset = assets.create(pid, "character", "本集主角", "红衣", "")
    shots.create(ep["id"], "特写", "", 3, [linked_asset["id"]])
    for default, name in ((True, "默认画风"), (True, "默认画风二"), (False, "备选画风")):
        knowledge.create_affix(project_id=pid, name=name, category="general",
                               positive="水墨", negative="霓虹", is_default=default,
                               sort_order=0, created_by=None)

    client = as_role("editor")
    resp = client.get(f"/api/documents/{row['id']}/ai-options",
                      params={"operation": "prompt"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # 不勾 include_assets 也照样给清单：勾选框在勾选之前就要画出来
    assert data["asset_count"] == 3
    items = data["available_assets"]
    assert [a["id"] for a in items] == [linked_asset["id"], own["id"], shared["id"]]
    assert items[0]["is_linked"] is True
    assert items[1]["is_linked"] is False and items[2]["is_linked"] is False
    assert items[0]["kind"] == "character" and items[0]["kind_label"] == ASSET_KINDS["character"]
    assert items[0]["name"] == "本集主角"
    assert items[1]["kind_label"] == ASSET_KINDS["scene"]
    assert items[2]["kind_label"] == ASSET_KINDS["prop"]
    assert data["default_affix_count"] == 2
    # 清单顺序与上下文拼装顺序同一口径
    ctx = build_doc_ai_context(row, operation="prompt", include_assets=True)
    assert ctx["text"].index("本集主角") < ctx["text"].index("本项目街景") < ctx["text"].index("公共道具")


def test_精细点选只带所选资产并冻进作业快照(as_role, text_route, fresh_project):
    """asset_ids=[a1]：计价只算 a1，提示词只含 a1，作业 refs 记下实际带入的 asset_ids。"""
    pid = fresh_project()
    row = services.create_document(pid, None, "novel", "当前稿", BASE_TEXT, "测试")["row"]
    a1 = assets.create(pid, "scene", "选中街景", "青砖长街", "")
    assets.create(pid, "prop", "未选灯笼", "红灯笼", "")
    client = as_role("editor")
    path = f"/api/documents/{row['id']}"

    ctx = build_doc_ai_context(row, operation="polish", include_assets=True, asset_ids=[a1["id"]])
    assert "选中街景" in ctx["text"] and "未选灯笼" not in ctx["text"]
    assert ctx["asset_ids"] == [a1["id"]] and ctx["asset_count"] == 1

    opt = client.get(path + "/ai-options", params={
        "operation": "polish", "include_assets": True, "asset_ids": [a1["id"]]}).json()
    assert opt["context_chars"] == ctx["chars"] == len(ctx["text"])
    assert opt["context_summary"] == ctx["summary"]
    assert "1 项资产设定" in opt["context_summary"]
    assert opt["estimated_quantity"] == docai.estimate_quantity(len(BASE_TEXT) + ctx["chars"], 4096)
    # 清单与总数不受点选影响：没被勾中的资产仍要画在勾选框里
    assert opt["asset_count"] == 2 and len(opt["available_assets"]) == 2

    job = client.post(path + "/ai-jobs", json={
        "operation": "polish", "scope": "document", "include_assets": True,
        "asset_ids": [a1["id"]], "user_confirmed_cloud": True,
        "estimate": _estimate(quantity=opt["estimated_quantity"])})
    assert job.status_code == 202, job.text
    saved = job_repo.get(job.json()["job_id"])
    assert "选中街景" in saved["prompt_snapshot"]
    assert "未选灯笼" not in saved["prompt_snapshot"]
    refs = json.loads(saved["input_refs_json"])[0]
    assert refs["asset_ids"] == [a1["id"]] and refs["include_assets"] is True


def test_精细筛选空选时prompt只带默认画风独享预算(as_role, text_route, fresh_project):
    """asset_filter=True 且未传 asset_ids＝空选：prompt 模式只带默认画风，且画风独享全额预算。"""
    pid = fresh_project()
    row = services.create_document(pid, None, "novel", "当前稿", BASE_TEXT, "测试")["row"]
    assets.create(pid, "scene", "本项目街景", "青砖长街", "")
    knowledge.create_affix(project_id=pid, name="默认画风", category="general",
                           positive="水墨" * 1200, negative="霓虹", is_default=True,
                           sort_order=0, created_by=None)
    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    resp = client.get(path + "/ai-options", params={
        "operation": "prompt", "include_assets": True, "asset_filter": True})
    assert resp.status_code == 200, resp.text
    opt = resp.json()

    ctx = build_doc_ai_context(row, operation="prompt", include_assets=True, asset_ids=[])
    assert ctx["asset_count"] == 0 and ctx["asset_ids"] == [] and ctx["affix_count"] == 1
    assert "【资产设定】" not in ctx["text"] and "本项目街景" not in ctx["text"]
    assert "【项目默认画风词缀】" in ctx["text"]
    # 空选时画风独享全额预算：长词缀不再被资产挤到一半
    assert ctx["chars"] > CONTEXT_ASSETS_MAX_CHARS // 2
    legacy = build_doc_ai_context(row, operation="prompt", include_assets=True)
    assert "本项目街景" in legacy["text"] and ctx["chars"] > legacy["chars"]
    assert opt["context_chars"] == ctx["chars"] and opt["context_summary"] == ctx["summary"]
    assert "1 项默认画风词缀" in opt["context_summary"]
    assert "资产设定" not in opt["context_summary"]
    # 不带 asset_filter 的旧调用行为不变：include_assets=True 仍带全部资产
    plain = client.get(path + "/ai-options", params={
        "operation": "prompt", "include_assets": True}).json()
    assert plain["context_chars"] == legacy["chars"]

    job = client.post(path + "/ai-jobs", json={
        "operation": "prompt", "include_assets": True, "asset_ids": [],
        "user_confirmed_cloud": True,
        "estimate": _estimate(quantity=opt["estimated_quantity"])})
    assert job.status_code == 202, job.text
    saved = job_repo.get(job.json()["job_id"])
    assert "【项目默认画风词缀】" in saved["prompt_snapshot"]
    assert "本项目街景" not in saved["prompt_snapshot"]
    assert json.loads(saved["input_refs_json"])[0]["asset_ids"] == []


def test_精细点选拒绝不存在与跨项目资产(as_role, text_route, fresh_project):
    """不存在或别的项目自有的资产 ID：两个入口都 404，且不落作业。"""
    row, _ = _make_doc(fresh_project)
    foreign = assets.create(fresh_project("outsider"), "prop", "别家道具", "秘密", "")
    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    with get_conn() as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    for ids in ([999999], [foreign["id"]]):
        for include in (True, False):
            for resp in (client.get(path + "/ai-options", params={
                             "operation": "polish", "include_assets": include, "asset_ids": ids}),
                         client.post(path + "/ai-jobs", json={
                             "operation": "polish", "scope": "document", "include_assets": include,
                             "asset_ids": ids, "estimate": _estimate(),
                             "user_confirmed_cloud": True})):
                assert resp.status_code == 404, resp.text
                assert resp.json()["detail"] == "参考资产不存在"
    with get_conn() as conn:
        after = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    assert after == before


def test_精细点选去重保序且上限五十(as_role, text_route, fresh_project):
    """重复 ID 去重保序；点选顺序优先于清单排序；超过 50 项两个入口都 422。"""
    pid = fresh_project()
    row = services.create_document(pid, None, "novel", "当前稿", BASE_TEXT, "测试")["row"]
    a1 = assets.create(pid, "prop", "甲道具", "甲", "")
    a2 = assets.create(pid, "scene", "乙场景", "乙", "")
    # 仓储清单顺序是 prop 在前；点选 [a2, a1, a2] 必须按点选顺序去重带入
    ctx = build_doc_ai_context(row, include_assets=True,
                               asset_ids=[a2["id"], a1["id"], a2["id"]])
    assert ctx["asset_ids"] == [a2["id"], a1["id"]] and ctx["asset_count"] == 2
    assert ctx["text"].index("乙场景") < ctx["text"].index("甲道具")
    with pytest.raises(docai.DocAiInvalid):
        build_doc_ai_context(row, include_assets=True, asset_ids=list(range(1, 52)))

    client = as_role("editor")
    path = f"/api/documents/{row['id']}"
    resp = client.get(path + "/ai-options", params={
        "operation": "polish", "include_assets": True, "asset_ids": list(range(1, 52))})
    assert resp.status_code == 422, resp.text
    assert "最多只能选择 50 项资产" in resp.json()["detail"]
    resp = client.post(path + "/ai-jobs", json={
        "operation": "polish", "scope": "document", "include_assets": True,
        "asset_ids": list(range(1, 52)), "estimate": _estimate(),
        "user_confirmed_cloud": True})
    assert resp.status_code == 422, resp.text
