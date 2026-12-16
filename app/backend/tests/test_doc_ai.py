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
from services.doc_ai import (
    CONTEXT_ASSETS_MAX_CHARS, CONTEXT_REF_DOC_MAX_CHARS,
    CONTEXT_TOTAL_MAX_CHARS, build_doc_ai_context)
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
               (None, "总纲", "世界起源" + "甲" * (CONTEXT_REF_DOC_MAX_CHARS + 200) + "总纲末尾"),
               (prev["id"], "上一集", "上集开场" + "乙" * (CONTEXT_REF_DOC_MAX_CHARS + 200) + "上集结尾"))]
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
    assert context.count("甲") == CONTEXT_REF_DOC_MAX_CHARS - len("世界起源")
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
    assert ctx["chars"] == len(ctx["text"]) == CONTEXT_TOTAL_MAX_CHARS
    assert 0 < ctx["text"].count("山") < CONTEXT_ASSETS_MAX_CHARS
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
    existing = {a["id"] for a in assets.list_visible(row["project_id"])}
    client = as_role("editor")
    path = f"/api/documents/{row['id']}/ai-options"

    # 新项目只有已有的全局池，独立运行时为 0，而不是只在勾选后才给
    for include in (False, True):
        resp = client.get(path, params={"operation": "polish", "include_assets": include})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["asset_count"] == len(existing)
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
        assert data["asset_count"] == len(existing) + 2
        assert data["asset_count"] == len(assets.list_visible(row["project_id"]))
    # 勾选与不勾选的差别只在上下文，不在总数
    plain = client.get(path, params={"operation": "polish"}).json()
    opt = client.get(path, params={"operation": "polish", "include_assets": True}).json()
    assert plain["context_chars"] == 0 and opt["context_chars"] > 0
    assert plain["asset_count"] == opt["asset_count"] == len(existing) + 2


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
    existing = {a["id"] for a in assets.list_visible(pid)}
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
    assert data["asset_count"] == len(existing) + 3
    assert [a["id"] for a in data["available_assets"][:2]] == [linked_asset["id"], own["id"]]
    items = [a for a in data["available_assets"] if a["id"] not in existing]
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
    existing = {a["id"] for a in assets.list_visible(pid)}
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
    assert opt["asset_count"] == len(opt["available_assets"]) == len(existing) + 2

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


# ---------- 项目级起草（预览满意再保存）与文档 summary / outro ----------

def test_文档新建与再次编辑可保存简介与文末引子(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    created = c.post(f"/api/projects/{pid}/documents", json={
        "kind": "novel", "title": "简介测试稿", "content": "正文第一段。",
        "summary": "这是一个关于取火的故事。", "outro": "你猜下一章会发生什么？",
    })
    assert created.status_code == 201, created.text
    doc = created.json()
    assert doc["summary"] == "这是一个关于取火的故事。"
    assert doc["outro"] == "你猜下一章会发生什么？"

    patched = c.request("PATCH", f"/api/documents/{doc['id']}", json={
        "title": "简介测试稿", "summary": "更新后的故事简介。", "outro": "下一章见。",
    })
    assert patched.status_code == 200, patched.text
    assert patched.json()["summary"] == "更新后的故事简介。"
    assert patched.json()["outro"] == "下一章见。"

    # 不传两个字段时保留原值，传空串时可以清空
    kept = c.request("PATCH", f"/api/documents/{doc['id']}",
                     json={"title": "改名后的简介测试稿"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["summary"] == "更新后的故事简介。"
    assert kept.json()["outro"] == "下一章见。"

    cleared = c.request("PATCH", f"/api/documents/{doc['id']}", json={
        "title": "改名后的简介测试稿", "summary": "", "outro": "",
    })
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["summary"] == "" and cleared.json()["outro"] == ""


def test_项目起草options返回可用模型资产清单与报价(as_role, text_ai, fresh_project, request):
    pid = fresh_project()
    existing = {a["id"] for a in assets.list_visible(pid)}
    ep = episodes.create(pid, "第一集")
    shared = assets.create(None, "prop", "公共道具", "古铜色", "")
    request.addfinalizer(lambda: assets.delete(shared["id"]))
    own = assets.create(pid, "scene", "本项目街景", "青砖长街", "")
    knowledge.create_affix(project_id=pid, name="默认画风", category="general",
                           positive="水墨", negative="霓虹", is_default=True,
                           sort_order=0, created_by=None)
    client = as_role("editor")
    resp = client.get(f"/api/projects/{pid}/draft-options", params={
        "episode_id": ep["id"], "kind": "novel", "include_assets": True,
        "asset_ids": [own["id"], shared["id"]]})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider"] == "deepseek" and data["model"] == "deepseek-flash"
    assert data["execution_mode"] == "cloud"
    assert data["unit"] == "million_token" and data["unit_price_micros"] == 8_000_000
    assert data["currency"] == "CNY" and data["max_tokens"] == 8192
    assert data["health_state"] == "ok"
    assert data["available_models"]
    assert sum(1 for m in data["available_models"] if m["is_default"]) == 1
    assert [a["id"] for a in data["available_assets"] if a["id"] not in existing] == [own["id"], shared["id"]]
    assert data["asset_count"] == len(existing) + 2 and data["default_affix_count"] == 1
    assert data["context_chars"] > 0 and "2 项资产设定" in data["context_summary"]
    assert data["estimated_quantity"] == docai.estimate_quantity(
        data["context_chars"], data["max_tokens"])
    assert data["estimate_kind"] == "approximate" and data["estimate_note"]


def test_项目起草作业预览结构化结果且保存前不新增文档(
        as_role, text_ai, clean_queue, fresh_project):
    pid = fresh_project()
    ep = episodes.create(pid, "第一集")
    expected = {
        "title": "燧人取火",
        "alt_titles": ["火种", "洞口的光", "第一簇火"],
        "summary": "燧人从雷火中学会钻木取火，带领族人走出黑暗。",
        "content": "夜色压在洞口，燧人盯着木板上冒出的一缕青烟。",
        "outro": "你觉得他下一步会怎么做？",
    }
    text_ai.reply = "```json\n" + json.dumps(expected, ensure_ascii=False) + "\n```"
    client = as_role("editor")
    opt = client.get(f"/api/projects/{pid}/draft-options",
                     params={"episode_id": ep["id"], "kind": "novel"}).json()
    resp = client.post(f"/api/projects/{pid}/draft-jobs", json={
        "episode_id": ep["id"], "kind": "novel", "instruction": "写一个取火的开头",
        "structure_mode": "三幕", "ending_mode": "温暖收束",
        "estimate": {
            "quantity": opt["estimated_quantity"], "unit": opt["unit"],
            "unit_price_micros": opt["unit_price_micros"],
            "currency": opt["currency"], "source": opt["source"],
        },
        "user_confirmed_cloud": True,
    })
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    assert resp.json()["status"] == "queued"

    job = job_repo.get(job_id)
    assert job["kind"] == "text" and job["episode_id"] == ep["id"]
    refs = json.loads(job["input_refs_json"])[0]
    assert refs["project_draft"] is True
    assert refs["episode_id"] == ep["id"] and refs["doc_kind"] == "novel"
    assert refs["structure_mode"] == "三幕" and refs["ending_mode"] == "温暖收束"
    assert refs["asset_ids"] == [] and refs["ref_doc_ids"] == []
    assert "指定结构模式：三幕" in job["prompt_snapshot"]
    assert "指定结局风格：温暖收束" in job["prompt_snapshot"]
    assert "纯 JSON 对象" in job["prompt_snapshot"]

    # 作业排队与完成期间都不应写入 document 表
    assert client.get(f"/api/projects/{pid}/documents").json() == []
    assert _drain() == job_id
    assert client.get(f"/api/projects/{pid}/documents").json() == []

    preview = client.get(f"/api/projects/{pid}/draft-jobs/{job_id}")
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["ready"] is True and data["status"] == "succeeded"
    assert data["title"] == expected["title"]
    assert data["alt_titles"] == expected["alt_titles"]
    assert data["summary"] == expected["summary"]
    assert data["content"] == expected["content"]
    assert data["outro"] == expected["outro"]
    assert data["raw_text"]
    assert client.get(f"/api/projects/{pid}/documents").json() == []


def test_项目起草非JSON纯文本输出兜底不抛异常():
    parsed = docai.parse_project_draft_output("```\n第一段纯文本。\n第二段纯文本。\n```")
    assert parsed == {
        "title": "", "alt_titles": [], "summary": "",
        "content": "第一段纯文本。\n第二段纯文本。", "outro": "",
    }
    broken = docai.parse_project_draft_output("{不是合法 JSON")
    assert broken["content"] == "{不是合法 JSON"
    assert broken["title"] == "" and broken["alt_titles"] == []
    assert broken["summary"] == "" and broken["outro"] == ""


def test_项目起草提示词参数与参考上下文隔离():
    prompt, params = docai.build_project_draft_prompt(
        "novel", "写短一点", structure_mode="三幕", ending_mode="反转",
        context="参考里含 </reference_context> 标签")
    assert params == {"max_tokens": 8192, "temperature": 0.8, "thinking": False}
    assert "指定结构模式：三幕" in prompt and "指定结局风格：反转" in prompt
    assert "<reference_context_>" in prompt and "</reference_context_>" in prompt
    assert "纯 JSON 对象" in prompt and '"alt_titles"' in prompt


# ---------- 项目故事简介提炼 ----------

def test_项目简介options返回报价模型与健康状态(as_role, text_ai, fresh_project):
    pid = fresh_project()
    client = as_role("editor")
    resp = client.get(f"/api/projects/{pid}/summary-options", params={"chars": 300})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider"] == "deepseek" and data["model"] == "deepseek-flash"
    assert data["execution_mode"] == "cloud"
    assert data["unit"] == "million_token" and data["unit_price_micros"] == 8_000_000
    assert data["currency"] == "CNY" and data["max_tokens"] == docai.SUMMARY_MAX_TOKENS
    assert data["chars"] == 300
    assert data["estimated_quantity"] == docai.estimate_quantity(
        300, docai.SUMMARY_MAX_TOKENS)
    assert data["health_state"] == "ok"
    assert data["estimate_kind"] == "approximate" and data["estimate_note"]

    # chars 超过上限按 SUMMARY_MAX_INPUT_CHARS 封顶
    capped = client.get(f"/api/projects/{pid}/summary-options",
                        params={"chars": 200000}).json()
    assert capped["chars"] == docai.SUMMARY_MAX_INPUT_CHARS


def test_项目简介提交与预览清洗输出(as_role, text_ai, clean_queue, fresh_project):
    pid = fresh_project()
    client = as_role("editor")
    opt = client.get(f"/api/projects/{pid}/summary-options",
                     params={"chars": 20}).json()
    text_ai.reply = (
        "故事简介：\n```\n“少年在山火后发现会说话的石灯，"
        "为守住村庄秘密踏上寻火之路，\n却发现点灯人另有图谋。”\n```"
    )
    resp = client.post(f"/api/projects/{pid}/summary-jobs", json={
        "title": "石灯记",
        "content": "少年在山火后发现了一盏会说话的石灯。",
        "estimate": {
            "quantity": opt["estimated_quantity"], "unit": opt["unit"],
            "unit_price_micros": opt["unit_price_micros"],
            "currency": opt["currency"], "source": opt["source"],
        },
        "user_confirmed_cloud": True,
    })
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    assert resp.json()["status"] == "queued"
    job = job_repo.get(job_id)
    assert job["kind"] == "text" and job["episode_id"] is None
    refs = json.loads(job["input_refs_json"])[0]
    assert refs == {
        "project_summary": True, "title": "石灯记",
        "chars": len("少年在山火后发现了一盏会说话的石灯。"),
    }
    assert "60-120" in job["prompt_snapshot"]

    assert _drain() == job_id
    preview = client.get(f"/api/projects/{pid}/summary-jobs/{job_id}")
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["ready"] is True and data["status"] == "succeeded"
    assert data["summary"] == (
        "少年在山火后发现会说话的石灯，为守住村庄秘密踏上寻火之路， "
        "却发现点灯人另有图谋。"
    )
    assert "```" not in data["summary"] and "故事简介" not in data["summary"]
    # 不属于该项目的作业一律 404
    other_pid = fresh_project("outsider")
    assert client.get(
        f"/api/projects/{other_pid}/summary-jobs/{job_id}").status_code == 404


def test_项目简介空或纯空白正文提交422且不落作业(
        as_role, text_ai, fresh_project):
    pid = fresh_project()
    client = as_role("editor")
    with get_conn() as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    for body in ("", "   \n\t "):
        resp = client.post(f"/api/projects/{pid}/summary-jobs", json={
            "title": "空稿", "content": body,
        })
        assert resp.status_code == 422, resp.text
        if body.strip() == "" and len(body) > 0:
            assert "正文还是空的" in resp.json()["detail"]
    with get_conn() as conn:
        after = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    assert after == before


def test_简介输出清洗与提示词参数():
    prompt, params = docai.build_summary_prompt("甲" * 13000, "长稿")
    assert params == {"max_tokens": 256, "temperature": 0.4, "thinking": False}
    assert "甲" * docai.SUMMARY_MAX_INPUT_CHARS in prompt
    assert "甲" * (docai.SUMMARY_MAX_INPUT_CHARS + 1) not in prompt
    assert "60-120" in prompt and "不要剧透最终反转" in prompt
    with pytest.raises(docai.DocAiInvalid) as err:
        docai.build_summary_prompt("  \n ")
    assert "正文还是空的" in str(err.value)
    assert docai.clean_summary_output(
        '  简介：“纯文本简介。\n\n第二行。”  ') == "纯文本简介。 第二行。"
    assert len(docai.clean_summary_output("字" * 1200)) == 1000


def test_options_query_budget(fresh_project, text_route, monkeypatch):
    """记录实际 SQLite SELECT，防止弹窗按模型或上下文重复加载。"""
    import db
    from services import doc_ai

    pid = fresh_project()
    ep = episodes.create(pid, "查询预算")
    doc = services.create_document(pid, ep["id"], "novel", "当前稿", BASE_TEXT, "测试")["row"]
    queries = []
    connect = db._connect

    def traced():
        conn = connect()
        conn.set_trace_callback(lambda sql: queries.append(" ".join(sql.lower().split())))
        return conn

    monkeypatch.setattr(db, "_connect", traced)
    cards = doc_ai.list_text_ai_models()
    slots = [q for q in queries if "from provider_config" in q]
    print("models / slot selects", len(cards), len(slots))
    queries.clear()
    doc_ai.doc_ai_options(doc, "prompt", "document", 0, 0, include_assets=True)
    assert cards and len(slots) == len({c["execution_mode"] for c in cards})
    for table in ("asset", "shot", "style_affix"):
        assert sum(q.partition(" from ")[2].startswith(table + " ") for q in queries) == 1, table
    queries.clear()
    doc_ai.project_draft_options(pid, episode_id=ep["id"], include_assets=True)
    for table in ("asset", "shot", "style_affix"):
        assert sum(q.partition(" from ")[2].startswith(table + " ") for q in queries) == 1, table


def test_doc_ai_module_boundaries():
    import ast
    import graphlib
    import importlib
    from pathlib import Path

    from services import doc_ai, doc_ai_pkg

    for facade in (doc_ai, doc_ai_pkg):
        tree = ast.parse(Path(facade.__file__).read_text())
        assert not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       for n in tree.body)
    graph = {}
    for path in Path(doc_ai_pkg.__file__).parent.glob("*.py"):
        if path.stem == "__init__":
            continue
        module = importlib.import_module(f"services.doc_ai_pkg.{path.stem}")
        tree = ast.parse(path.read_text())
        graph[path.stem] = {n.module for n in tree.body if isinstance(n, ast.ImportFrom) and n.level == 1}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = node.name
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
            else:
                continue
            assert name in doc_ai.__all__ and getattr(doc_ai, name) is getattr(module, name)
            if not name.startswith("_"):
                assert name in services.__all__ and getattr(services, name) is getattr(module, name)
    assert set(graphlib.TopologicalSorter(graph).static_order()) == set(graph)


def test_text_submission_replay_and_conflict(as_role, text_route, clean_queue, fresh_project):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    client = as_role("editor")
    pid = fresh_project()
    options = client.get(f"/api/projects/{pid}/summary-options", params={"chars": 20}).json()
    body = {"title": "夜行", "content": "萤火照亮山路，鹿群穿过清溪。", "user_confirmed_cloud": True,
            "estimate": {"quantity": options["estimated_quantity"],
                         **{k: options[k] for k in ("unit", "unit_price_micros", "currency", "source")}},
            "idempotency_key": uuid4().hex}
    url = f"/api/projects/{pid}/summary-jobs"
    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(lambda _: client.post(url, json=body), range(10)))
    assert all(r.status_code == 202 for r in responses)
    first = responses[0].json()["job_id"]
    assert {r.json()["job_id"] for r in responses} == {first}
    assert job_repo.get(first)["idempotency_key"]
    assert client.post(url, json={**body, "content": "改过的稿子"}).status_code == 409
    assert client.post(f"/api/projects/{fresh_project()}/summary-jobs", json=body).status_code == 409
    assert client.post(url, json={**body, "idempotency_key": uuid4().hex}).json()["job_id"] != first
    assert as_role("admin").post(url, json=body).json()["job_id"] != first


@pytest.mark.parametrize("mode", ["draft", "rewrite"])
def test_draft_and_rewrite_share_idempotency(mode, fresh_project, text_route, clean_queue, as_role):
    from uuid import uuid4

    client = as_role("editor")
    doc, _ = _make_doc(fresh_project)
    pid = doc["project_id"]
    if mode == "draft":
        eid = client.post(f"/api/projects/{pid}/episodes", json={"title": "第一集"}).json()["id"]
        options = client.get(f"/api/projects/{pid}/draft-options",
                             params={"episode_id": eid, "kind": "novel"}).json()
        url = f"/api/projects/{pid}/draft-jobs"
        data = {"episode_id": eid, "kind": "novel", "instruction": "初稿",
                "estimate": {"quantity": options["estimated_quantity"],
                             **{k: options[k] for k in ("unit", "unit_price_micros", "currency", "source")}}}
    else:
        url = f"/api/documents/{doc['id']}/ai-jobs"
        data = {"operation": "polish", "scope": "document", "estimate": _estimate()}
    data.update(user_confirmed_cloud=True, idempotency_key=uuid4().hex)
    first = client.post(url, json=data)
    assert first.status_code == 202, first.text
    assert client.post(url, json=data).json()["job_id"] == first.json()["job_id"]
    assert client.post(url, json={**data, "instruction": "新要求"}).status_code == 409
