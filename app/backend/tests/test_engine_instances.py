"""引擎实例与本机服务型引擎的接线（W-B：CR-ENGINE-001 的 CR-001／CR-002／CR-005）。

这一批用例守的是四条会被"顺手做通"的口子，每条都对着文档里写过的边界：

1. **实例不替代规格**（v1.1 边界①）：`engine_code` 不在清单里就必须被拒，
   否则模型中心会长出第二份"什么能跑"。
2. **健康不落库**（v1.1 边界②）：列表里的 `health_state` 是现查值，库里没有那一列。
   这条由"表里出现这几列就该红"钉住——删列这种事只会在有人加它的时候发生。
3. **甲闸门两条提交路都要过**（G1b 已裁＝甲）：默认轨与显式选择一视同仁。
4. **CI 上没有 Draw Things 也不许变红**：探测与 HTTP 一律 monkeypatch 假造；
   真机那一条走 `tools/`，不混进单测。

patch 的是 `engines.probe` 这个**模块属性**：`adapters.health`、`runners._draw_things`、
`services._service_engine_gate` 都是运行时调 `engines.probe(...)`，所以改一处三处齐变。
这顺带证明了一件事——这一族代码没有各自再写一份探测。
"""
from __future__ import annotations

import base64
import io
import json
import socket
import ssl
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from unittest.mock import Mock

import pytest

import adapters
import engine_http_run
import engines
import runners
import safenet
import services
from repositories.engine_instances import EngineInstanceError, engine_instances
from repositories.jobs import jobs as job_repo
from repositories.model_center import model_center

SLOT = "http://127.0.0.1:7860"


@pytest.mark.parametrize(("host", "timeout", "error", "attempts"), [
    ("192.0.2.1", 0.8, URLError(TimeoutError("_ssl.c:989: The handshake operation timed out")), 2),
    ("localhost", None, socket.timeout("timed out"), 2),
    ("localhost", 0.8, URLError(ssl.SSLError("The handshake operation timed out")), 1),
    ("127.0.0.1", 0.8, TimeoutError("timed out"), 1),
    ("[::1]", 0.8, socket.timeout("timed out"), 1),
])
def test_engine_probe_transient_timeout(monkeypatch, host, timeout, error, attempts):
    monkeypatch.setattr(engines, "_PROBE_CACHE", {})
    opened = Mock(side_effect=[error, io.BytesIO(b'{"model":"recovered"}')])
    monkeypatch.setattr(safenet, "safe_urlopen", opened)
    monkeypatch.setattr(engines.time, "sleep", Mock())
    endpoint = f"https://{host}:7860"
    status = engines.probe("draw_things", endpoint, fresh=True, timeout=timeout)
    assert opened.call_count == attempts
    if attempts == 2:
        assert status.state == "ok" and status.values["model"] == "recovered"
    else:
        assert status.state == "missing" and status.soft
        assert engines.peek("draw_things", endpoint) is None


def test_probe_exhausts_tls_timeouts(monkeypatch):
    error = URLError(ssl.SSLError("_ssl.c:989: The handshake operation timed out"))
    opened = Mock(side_effect=error)
    monkeypatch.setattr(safenet, "safe_urlopen", opened)
    monkeypatch.setattr(engines.time, "sleep", Mock())
    status = engines.probe("comfyui", "https://192.0.2.2", fresh=True, timeout=5)
    assert opened.call_count == 3
    assert status.state == "missing" and status.soft
    assert "handshake operation timed out" in status.detail


# ---------- 仓储层：端点形状与键不可改 ----------

@pytest.mark.parametrize("bad,keyword", [
    ("", "不能空"),
    ("127.0.0.1:7860", "只接受 http:// 或 https://"),
    ("ftp://127.0.0.1:7860", "只接受 http:// 或 https://"),
    ("http://u:p@127.0.0.1:7860", "不许带用户名或口令"),
    ("http://127.0.0.1:7860?token=x", "不许带查询串"),
    ("http://127.0.0.1:80", "端口"),
    ("https://example.com:80", "端口"),
    ("http://127.0.0.1:7860/sdapi", "不要带路径"),
])
def test_端点形状逐条拦住(bad, keyword):
    with pytest.raises(EngineInstanceError) as exc:
        engine_instances.create({"engine_code": "draw_things", "endpoint": bad})
    assert keyword in str(exc.value)


def test_https云端隧道端点允许登记():
    row = engine_instances.create({
        "engine_code": "comfyui",
        "endpoint": "https://demo-colab-node.trycloudflare.com/",
        "label": "Colab L4",
    })
    try:
        assert row["endpoint"] == "https://demo-colab-node.trycloudflare.com"
        import services
        listed = services.engines_payload()
        matched = [x for x in listed["items"] if x["id"] == row["id"]]
        assert matched and matched[0]["can_control"] is False
        assert matched[0]["launch_ready"] is False
        with pytest.raises(services.ModelOperationError) as exc:
            services.launch_engine(row["id"], {"id": 1})
        assert exc.value.status_code == 422
    finally:
        engine_instances.delete(row["id"])


def test_同一端点不许登记两次():
    first = engine_instances.create({"engine_code": "draw_things",
                                     "endpoint": "http://127.0.0.1:7901"})
    try:
        with pytest.raises(EngineInstanceError) as exc:
            engine_instances.create({"engine_code": "draw_things",
                                     "endpoint": "http://127.0.0.1:7901"})
        assert f"#{first['id']}" in str(exc.value)
    finally:
        engine_instances.delete(first["id"])


def test_端点是键改不了():
    row = engine_instances.create({"engine_code": "draw_things",
                                   "endpoint": "http://127.0.0.1:7902"})
    try:
        with pytest.raises(EngineInstanceError) as exc:
            engine_instances.update(row["id"], {"endpoint": "http://127.0.0.1:7903"})
        assert "新建一条" in str(exc.value)
    finally:
        engine_instances.delete(row["id"])


def test_实例表里没有健康列():
    """v1.1 边界②的硬钉子：这几列一旦被加回来，这条就该红。"""
    row = engine_instances.create({"engine_code": "draw_things",
                                   "endpoint": "http://127.0.0.1:7904"})
    try:
        for forbidden in ("health_status", "detected_version", "last_probed_at",
                          "last_error_code", "last_error_summary"):
            assert forbidden not in set(row.keys()), f"实例表不该存结论：{forbidden}"
    finally:
        engine_instances.delete(row["id"])


# ---------- 路由层 ----------

def test_清单外的引擎被拒(as_role):
    response = as_role("admin").post("/api/engines",
                                     json={"engine_code": "not_in_manifest",
                                           "endpoint": "http://127.0.0.1:7905"})
    assert response.status_code == 422
    assert "改规格" in response.json()["detail"]


def test_建实例_列表带最近检查结果_且探测不建Job(monkeypatch, as_role):
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "ok", "服务在线，当前模型 x.ckpt",
        {"endpoint": endpoint or SLOT, "model": "x.ckpt", "keys": 87}))
    monkeypatch.setattr(engines, "peek", lambda code, endpoint="": (
        engines.EngineStatus("ok", "服务在线", {"model": "x.ckpt"}), 0.0))
    c = as_role("admin")
    total_before = len(c.get("/api/jobs", params={"limit": 1}).json())
    created = c.post("/api/engines", json={"engine_code": "draw_things",
                                           "endpoint": SLOT,
                                           "display_name": "本机 DT"})
    assert created.status_code == 201, created.text
    instance_id = created.json()["id"]
    assert created.json()["warning"] == ""        # 探测成功就不该有提示
    try:
        items = c.get("/api/engines").json()["items"]
        hit = next(i for i in items if i["id"] == instance_id)
        assert hit["health_state"] == "ok" and hit["engine_model"] == "x.ckpt"
        assert hit["engine_label"] == "Draw Things（本机应用）"
        assert "local_http" in c.get("/api/engines").json()["connection_types"]
        assert len(c.get("/api/jobs", params={"limit": 1}).json()) == total_before, \
            "探测不许建 Job"
        probed = c.post(f"/api/engines/{instance_id}/probe")
        assert probed.status_code == 200 and probed.json()["state"] == "ok"
    finally:
        blocked = c.delete(f"/api/engines/{instance_id}")
        assert blocked.status_code == 422, "没带 confirm 必须挡"
        removed = c.delete(f"/api/engines/{instance_id}", params={"confirm": "1"})
        assert removed.status_code == 200


def test_连不上时仍建成但带回原话(monkeypatch, as_role):
    """登记一台还没启动的服务是合法动作：界面要知道"留下了但连不上"，
    而不是把这件事做成 4xx——那会让人以为自己的地址写错了。"""
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "missing", "http://127.0.0.1:7906 连不上：拒绝连接", {}))
    c = as_role("admin")
    response = c.post("/api/engines", json={"engine_code": "draw_things",
                                            "endpoint": "http://127.0.0.1:7906"})
    assert response.status_code == 201
    assert "连不上" in response.json()["warning"]
    c.delete(f"/api/engines/{response.json()['id']}", params={"confirm": "1"})


def test_非管理员看不到实例(as_role):
    assert as_role("editor").get("/api/engines").status_code == 403


# ---------- 甲闸门 ----------

def _gate_inputs(monkeypatch, live: str, artifact: str):
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "ok", "在线", {"endpoint": SLOT, "model": live}))
    monkeypatch.setattr(services.registration_repo, "find_registration",
                        lambda *a, **k: {"artifact_path": artifact, "enabled": 1})


def test_引擎选的与登记不符就拒绝(monkeypatch):
    _gate_inputs(monkeypatch, "othermodel_f16.ckpt", "noobaixlnaixl_f16.ckpt")
    with pytest.raises(services.JobInvalid) as exc:
        services._service_engine_gate("image", "local", "draw_things",
                                      "noobai-xl-epsilon-11")
    message = str(exc.value)
    assert "平台不代切模型" in message and "othermodel_f16.ckpt" in message


def test_相符就放行(monkeypatch):
    _gate_inputs(monkeypatch, "NOOBAIXLNAIXL_f16.CKPT", "noobaixlnaixl_f16.ckpt")
    services._service_engine_gate("image", "local", "draw_things",
                                  "noobai-xl-epsilon-11")


def test_登记没填权重路径时说清缺什么(monkeypatch):
    _gate_inputs(monkeypatch, "anything.ckpt", "")
    with pytest.raises(services.JobInvalid) as exc:
        services._service_engine_gate("image", "local", "draw_things",
                                      "noobai-xl-epsilon-11")
    assert "权重路径" in str(exc.value)


def test_服务连不上时不放行(monkeypatch):
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "missing", "连不上：拒绝连接", {}))
    with pytest.raises(services.JobInvalid) as exc:
        services._service_engine_gate("image", "local", "draw_things",
                                      "noobai-xl-epsilon-11")
    assert "现在不能用" in str(exc.value)


def test_mflux这类根本不过这道闸门(monkeypatch):
    """闸门第一句就 return：不是 SERVICE_ENGINES 的引擎不该被拖去连 HTTP。"""
    called = []
    monkeypatch.setattr(engines, "probe",
                        lambda *a, **k: called.append(a) or engines.EngineStatus(
                            "missing", "不该被调到", {}))
    services._service_engine_gate("image", "local", "mflux", "flux1-schnell")
    assert called == []


def test_默认轨那条路也过闸门(monkeypatch, as_role, seeded, provider_state, request):
    """显式选择与默认轨都要过——只挂一支会留下"没人核对"的缝。

    这里走的是默认轨：把 image×local 那一格配成 draw_things，提交时**不带**
    provider/model，让 `resolve_provider()` 自己解析出来。
    为什么不能改用显式选择来测这条：`submit_job` 的显式那一支第一步就要求
    与槽位一致（"请先改配置"），闸门在它后面——用显式路测这道闸门会假绿。
    这也顺带说明 W-B 还接不上"任务级选第二引擎"，那条要等候选池那一轮。
    """
    seen = []
    real = services._service_engine_gate

    def spy(*args):
        seen.append(args)
        return real(*args)

    # 2026-11-08 `services.py` 拆包后 `_service_engine_gate` 住在 `services/jobs.py`，
    # 而 `submit_job()` 与它是**同一个模块内的直接调用**（不走门面属性）。
    # 所以必须打在真模块上——打在 `services` 门面上不会影响任何调用。
    import services.jobs as services_jobs
    monkeypatch.setattr(services_jobs, "_service_engine_gate", spy)
    _gate_inputs(monkeypatch, "different.ckpt", "wanted.ckpt")
    instance = engine_instances.create({"engine_code": "draw_things", "endpoint": SLOT})
    request.addfinalizer(lambda: engine_instances.delete(instance["id"]))
    from repositories.providers import providers
    row = providers.slot("image", "local")
    providers.replace_many([{**dict(row), "provider": "draw_things",
                             "model": "noobai-xl-epsilon-11",
                             "enabled": 1, "is_default": 1}])
    response = as_role("admin").post("/api/jobs", json={
        "project_id": seeded["project_id"], "capability": "image",
        "prompt": "一只青铜爵", "params": {"width": 1024, "height": 1024, "steps": 4}})
    assert seen, "默认轨这条提交路没经过闸门"
    assert response.status_code == 422
    assert "不代切" in response.json()["detail"]


# ---------- 执行形状 ----------

def _job(job_id=91, **overrides):
    base = {"id": job_id, "capability": "image", "execution_mode": "local",
            "provider_code": "draw_things", "model_code": "noobai-xl-epsilon-11",
            "prompt_snapshot": "a red cube"}
    base.update(overrides)
    return base


def test_draw_things的spec与请求文件(monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "ok", "在线", {"endpoint": SLOT, "model": "m.ckpt"}))
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    spec = runners.build(_job(), {"width": 512, "height": 512, "steps": 4}, outputs)
    assert spec.runner == "draw_things" and spec.media == "image"
    assert spec.argv[1].endswith("engine_http_run.py")
    request = json.loads(Path(spec.meta["request_path"]).read_text(encoding="utf-8"))
    assert request["endpoint"] == SLOT
    assert request["path"] == "/sdapi/v1/txt2img"
    assert request["body"] == {"prompt": "a red cube", "width": 512,
                               "height": 512, "steps": 4}
    assert "seed" not in request["body"], "没给 seed 就不要发一个过去"
    assert spec.meta["engine_model"] == "m.ckpt"
    assert spec.expected[0].name.endswith("91-draw_things.png")


def test_服务不可用时不起进程(monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "probe", lambda code, endpoint="", **_:  engines.EngineStatus(
        "unknown", "还没有登记启用中的引擎实例", {}))
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    with pytest.raises(runners.RunnerUnavailable) as exc:
        runners.build(_job(job_id=92), {}, outputs)
    assert "还没有登记" in exc.value.message


def test_分支表与build一致():
    assert runners.has_branch("image", "draw_things")
    assert runners.has_branch("image", "mflux")
    assert not runners.has_branch("image", "not_a_provider")


# ---------- HTTP 脚本本体 ----------

def _call_script(monkeypatch, tmp_path, responses=None, extra=None, transport=None):
    """摆好请求文件、假造 urlopen、跑 main()，返回 (退出码, 产物, 回执)。

    `transport` 用来测失败分支（抛 HTTPError／URLError）；不给就用 `responses`
    排队。两种都必须走同一个 helper——否则 helper 会把失败分支的 patch 覆盖掉，
    测的就不是那条路。
    """
    if transport is None:
        queue = iter(responses or [])
        transport = lambda *a, **k: next(queue)      # noqa: E731
    # 2026-11-09：`engine_http_run` 不再直接用 `urlopen`，改成走
    # `safenet.safe_urlopen`（不跟随 3xx，防 Authorization 被 302 带去别的域）。
    # 替身跟着换地方——补丁打在**它真正调用的那个名字**上，
    # 否则这个 helper 会变成"patched 了没人用的函数"，六条用例全部假绿。
    monkeypatch.setattr(engine_http_run.safenet, "safe_urlopen", transport)
    out = tmp_path / "out.png"
    receipt = tmp_path / "receipt.json"
    request = tmp_path / "req.json"
    body = {"endpoint": SLOT, "path": "/sdapi/v1/txt2img",
            "body": {"prompt": "x", "width": 512, "height": 512, "steps": 4},
            "output": str(out), "receipt": str(receipt)}
    body.update(extra or {})
    request.write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["engine_http_run.py", str(request)])
    code = engine_http_run.main()
    payload = json.loads(receipt.read_text(encoding="utf-8")) if receipt.exists() else {}
    return code, out, payload


def test_脚本把base64落成png并写回执(monkeypatch, tmp_path):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 200
    code, out, payload = _call_script(monkeypatch, tmp_path, [
        io.BytesIO(json.dumps({"images": [base64.b64encode(png).decode()]}).encode()),
        io.BytesIO(json.dumps({"model": "m.ckpt"}).encode()),
    ])
    assert code == 0 and payload["ok"] is True
    assert out.read_bytes() == png
    assert payload["engine_model"] == "m.ckpt", "回执要能对上账：当时引擎选的是哪一档"
    assert "images" in payload["response_keys"]


def test_空images算失败且不写产物(monkeypatch, tmp_path):
    code, out, payload = _call_script(monkeypatch, tmp_path, [
        io.BytesIO(json.dumps({"images": []}).encode())])
    assert code == 1 and payload["error"] == "no_image"
    assert not out.exists(), "没有图就不许留一个空文件冒充成功"


def test_过小文件也算失败(monkeypatch, tmp_path):
    tiny = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 8).decode()
    code, out, payload = _call_script(monkeypatch, tmp_path, [
        io.BytesIO(json.dumps({"images": [tiny]}).encode())])
    assert code == 1 and payload["error"] == "empty_image"


def test_非200时把detail带回来(monkeypatch, tmp_path):
    import urllib.error

    def raise_422(*a, **k):
        raise urllib.error.HTTPError(SLOT, 422, "Unprocessable Entity", {}, None)

    code, out, payload = _call_script(monkeypatch, tmp_path, transport=raise_422)
    assert code == 1 and payload["error"] == "http_422"
    assert not out.exists()


def test_连不上时归一成engine_unreachable(monkeypatch, tmp_path):
    import urllib.error

    def raise_refused(*a, **k):
        raise urllib.error.URLError("Connection refused")

    code, out, payload = _call_script(monkeypatch, tmp_path, transport=raise_refused)
    assert code == 1 and payload["error"] == "engine_unreachable"
    assert " refused" in payload["message"]


def test_密钥只从环境变量名取(monkeypatch, tmp_path):
    monkeypatch.delenv("DT_SECRET", raising=False)
    code, out, payload = _call_script(monkeypatch, tmp_path, [],
                                      extra={"secret_env": "DT_SECRET"})
    assert code == 1 and payload["error"] == "secret_env_missing"
    assert "DT_SECRET" in payload["message"]      # 变量名可以说，值永远不说


# ---------- 清单本身 ----------

def test_引擎规格有出处():
    adapter = adapters.find("image", "local", "draw_things")
    assert adapter is not None
    assert adapter.params_source, "服务型引擎的参数也要有出处"
    assert adapter.home_env == "", "地址住在 engine_instance 表，不在环境变量"
    errors = adapters.validate_params(adapter, "noobai-xl-epsilon-11", {"width": 64})
    assert errors and "128" in errors[0], "128 这条实测下限要能拦住"


def test_探测留痕只由显式动作写(as_role):
    """0042：读路径一次都不写，显式探测才留痕。

    这条守的是 0040 那条"健康不落库"不被打穿的边界——0040 不许落的是**当前状态**
    （那会长出两份答案），0042 落的是**历史事件**（只追加、只提示队列影响，当前状态仍以实时探测为准）。
    所以判据不是"有没有写库"，而是"读接口会不会写"。
    """
    import engines
    from repositories.engine_instances import engine_probe_log

    c = as_role("admin")
    engines.forget_probes()
    made = c.post("/api/engines", json={
        "engine_code": "draw_things", "endpoint": "http://127.0.0.1:7891"}).json()
    iid = made["id"]
    try:
        # 建实例那一枪会留痕（source=create）——它是这台机器的第一个事实点
        rows = engine_probe_log.recent(iid)
        assert len(rows) == 1 and rows[0]["source"] == "create"
        before = len(rows)

        # 读列表三次：一条都不许新增
        for _ in range(3):
            item = next(i for i in c.get("/api/engines").json()["items"]
                        if i["id"] == iid)
            assert item["last_probe_source"] == "create"
            assert item["last_probe_at"]
        assert len(engine_probe_log.recent(iid)) == before, "读路径写了留痕"

        # 手动探测：多一条，且 source=manual、带耗时
        out = c.post(f"/api/engines/{iid}/probe").json()
        assert "latency_ms" in out
        rows = engine_probe_log.recent(iid)
        assert len(rows) == before + 1
        assert rows[0]["source"] == "manual"
        assert rows[0]["latency_ms"] is not None
        # 端点与引擎 code 冗余存了一份：实例被撤之后"当时探的是哪台"仍答得出来
        assert rows[0]["endpoint"] == "http://127.0.0.1:7891"
        assert rows[0]["engine_code"] == "draw_things"

        # 历史列表接口：最新在前，带年龄
        hist = c.get(f"/api/engines/{iid}/probes?limit=5").json()
        assert len(hist["items"]) == 2
        assert hist["items"][0]["source"] == "manual", "最新那条要排第一"
        assert hist["items"][0]["age_seconds"] is not None
        assert "实时探测" in hist["note"] and "等待作业" in hist["note"]
        assert len(engine_probe_log.recent(iid)) == before + 1, "查历史不应追加探测"
    finally:
        c.delete(f"/api/engines/{iid}?confirm=1")


def test_撤实例时探测历史跟着走(as_role):
    """0042 的外键是 CASCADE：实例没了，它的探测史不该变成孤儿行。

    但**历史作业不受影响**——那一条由 0040 保证（作业行冻结的是快照，不是外键）。
    """
    import db
    from repositories.engine_instances import engine_probe_log

    c = as_role("admin")
    made = c.post("/api/engines", json={
        "engine_code": "draw_things", "endpoint": "http://127.0.0.1:7892"}).json()
    iid = made["id"]
    assert len(engine_probe_log.recent(iid)) >= 1
    c.delete(f"/api/engines/{iid}?confirm=1")
    with db.get_conn() as conn:
        left = conn.execute("SELECT COUNT(*) FROM engine_probe_log WHERE instance_id = ?",
                            (iid,)).fetchone()[0]
    assert left == 0, "实例撤了，探测历史还在（外键没生效？）"


# ---------- ComfyUI 工作流 ----------

def test_comfyui已接探测与工作流执行():
    assert "comfyui" in engines.SERVICE_ENGINES
    assert engines._INFO_PATHS["comfyui"] == "/system_stats"
    assert runners.has_branch("image", "comfyui")
    assert runners.has_branch("video", "comfyui")


def test_comfyui的自述被翻译成人话():
    """`/system_stats` 的两种形态都要认：新版本看 `system.devices[]`，
    老版本看 `system.memory.total/free`。读不到就说读不到，不编一个数。
    """
    payload = {"system": {"comfyui_version": "0.3.40",
                          "python_version": "3.12.8",
                          "devices": [{"name": "mps", "type": "mps",
                                       "vram_total": 17_179_869_184,
                                       "vram_free": 5_368_709_120}]}}
    out = engines._describe("comfyui", payload)
    assert "0.3.40" in out["detail"]
    assert "16.0 GB" in out["detail"]        # 17179869184 B
    assert "5.0 GB" in out["detail"]         # 5368709120 B
    assert "服务在线" in out["detail"]

    # 老版本形态：没有 devices，内存落在 system.memory
    legacy = {"system": {"comfyui_version": "0.2.0",
                         "memory": {"total": 8_589_934_592, "free": 4_294_967_296}}}
    out2 = engines._describe("comfyui", legacy)
    assert "8.0 GB" in out2["detail"] and "4.0 GB" in out2["detail"]

    # 两个形态都读不到：如实说，不填 0
    out3 = engines._describe("comfyui", {"system": {}})
    assert "读不到" in out3["detail"]
    assert "0.0 GB" not in out3["detail"]


@pytest.fixture
def comfyui_instance():
    instance = engine_instances.create({
        "engine_code": "comfyui", "endpoint": "https://127.0.0.1:8188",
        "display_name": "ComfyUI 测试节点",
    })
    try:
        yield instance
    finally:
        engine_instances.delete(instance["id"])


@pytest.mark.parametrize("checkpoints,recommended", [
    (["base.ckpt", "realistic.safetensors", "custom/Illustrious-v2.safetensors", "pony.safetensors"],
     "custom/Illustrious-v2.safetensors"),
    (["base.ckpt", "realistic.safetensors"], "realistic.safetensors"),
    (["base.ckpt"], "base.ckpt"),
    ([], ""),
], ids=["anime-first", "safetensors-fallback", "first-fallback", "empty"])
def test_ComfyUI模型列表普通用户可读(as_role, comfyui_instance, monkeypatch,
                                     checkpoints, recommended):
    secret_env = "TEST_COMFYUI_CHECKPOINT_SECRET"
    monkeypatch.setenv(secret_env, "test-token")
    engine_instances.update(comfyui_instance["id"], {"shared_secret_env": secret_env})
    requests_seen = []

    def open_checkpoints(req, *, timeout):
        requests_seen.append(req.full_url)
        assert req.get_method() == "GET"
        assert timeout == 5
        headers = {name.lower(): value for name, value in req.header_items()}
        assert headers["authorization"] == "Bearer test-token"
        assert headers["x-shared-secret"] == "test-token"
        assert headers["ngrok-skip-browser-warning"] == "1"
        payload = {"CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": [checkpoints, {}]}},
        }}
        if req.selector.endswith(("/UNETLoader", "/LoraLoaderModelOnly")):
            payload = {}
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(safenet, "safe_urlopen", open_checkpoints)
    response = as_role("editor").get("/api/engines/comfyui/checkpoints")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "endpoint": "",
        "display_name": comfyui_instance["display_name"],
        "checkpoints": checkpoints,
        "recommended": recommended,
        "unets": [],
        "recommended_unet": "",
        "loras": [],
        "loras_probed": True,
        "error": "",
    }
    assert requests_seen == [
        f"{comfyui_instance['endpoint']}/object_info/CheckpointLoaderSimple",
        f"{comfyui_instance['endpoint']}/object_info/UNETLoader",
        f"{comfyui_instance['endpoint']}/object_info/LoraLoaderModelOnly",
    ]


def test_ComfyUI模型列表识别UNETLoader中的Kontext模型(as_role, comfyui_instance, monkeypatch):
    def open_models(req, *, timeout):
        if req.full_url.endswith("/object_info/UNETLoader"):
            payload = {"UNETLoader": {"input": {"required": {"unet_name": [
                ["flux1-dev-kontext_fp8_scaled.safetensors"], {},
            ]}}}}
        elif req.full_url.endswith("/object_info/LoraLoaderModelOnly"):
            payload = {}
        else:
            payload = {"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [
                ["anime_v1.safetensors"], {},
            ]}}}}
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(safenet, "safe_urlopen", open_models)
    response = as_role("editor").get("/api/engines/comfyui/checkpoints")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["checkpoints"] == ["anime_v1.safetensors"]
    assert body["recommended"] == "anime_v1.safetensors"
    assert body["unets"] == ["flux1-dev-kontext_fp8_scaled.safetensors"]
    assert body["recommended_unet"] == body["unets"][0]


@pytest.mark.parametrize("mode", ["installed", "404", "error"])
def test_comfyui_checkpoints_loras(comfyui_instance, monkeypatch, mode):
    loras = ["styles/anime.safetensors", "ink.safetensors"]

    def get_models(url, headers, timeout):
        loader = url.rsplit("/", 1)[-1]
        if loader == "LoraLoaderModelOnly":
            if mode == "404":
                raise HTTPError(url, 404, "Not Found", {}, None)
            if mode == "error":
                raise HTTPError(url, 502, "Bad Gateway", {}, None)
            field, names = "lora_name", loras
        elif loader == "CheckpointLoaderSimple":
            field, names = "ckpt_name", ["base.safetensors"]
        else:
            assert loader == "UNETLoader"
            return b"{}"
        return json.dumps({loader: {"input": {"required": {field: [names]}}}}).encode()

    monkeypatch.setattr(engine_http_run, "_comfyui_get", get_models)
    result = engines.comfyui_checkpoints(comfyui_instance["id"])
    assert result["ok"] is True
    assert result["checkpoints"] == ["base.safetensors"]
    assert result["loras"] == (loras if mode == "installed" else [])
    assert result["loras_probed"] is (mode != "error")


def test_ComfyUI模型列表无启用实例(as_role, comfyui_instance, monkeypatch):
    engine_instances.update(comfyui_instance["id"], {"enabled": False})

    def unexpected_request(*args, **kwargs):
        pytest.fail("没有启用实例时不应查询模型")

    monkeypatch.setattr(safenet, "safe_urlopen", unexpected_request)
    response = as_role("editor").get("/api/engines/comfyui/checkpoints")
    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "endpoint": "",
        "display_name": "",
        "checkpoints": [],
        "recommended": "",
        "unets": [],
        "recommended_unet": "",
        "loras": [],
        "loras_probed": False,
        "error": "没有启用中的 ComfyUI 引擎实例",
    }


@pytest.mark.parametrize("upstream,error", [
    (URLError("Connection refused"), "Connection refused"),
    (TimeoutError("timed out"), "timed out"),
    (b"not JSON", "不是有效的 JSON"),
    (b"{}", "缺少 ckpt_name"),
], ids=["offline", "timeout", "invalid-json", "invalid-structure"])
def test_ComfyUI模型列表查询失败(as_role, comfyui_instance, monkeypatch, upstream, error):
    attempts = []
    delays = []

    def open_checkpoints(req, *, timeout):
        attempts.append((req.get_method(), req.full_url, timeout))
        if isinstance(upstream, Exception):
            raise upstream
        return io.BytesIO(upstream)

    monkeypatch.setattr(safenet, "safe_urlopen", open_checkpoints)
    # 只替换读取模块自己的 time 引用，记录真实重试分支请求的退避，不影响其他线程。
    monkeypatch.setattr(engine_http_run, "time", SimpleNamespace(sleep=delays.append))
    response = as_role("editor").get("/api/engines/comfyui/checkpoints")
    assert response.status_code == 200
    request = ("GET", f"{comfyui_instance['endpoint']}/object_info/CheckpointLoaderSimple", 5)
    retryable = isinstance(upstream, Exception)
    assert attempts == [request] * (3 if retryable else 1)
    assert delays == ([0.6, 1.2] if retryable else [])
    body = response.json()
    assert body["ok"] is False
    assert body["endpoint"] == ""
    assert body["display_name"] == comfyui_instance["display_name"]
    assert body["checkpoints"] == [] and body["recommended"] == ""
    assert "查询失败" in body["error"] and error not in body["error"]


def test_comfyui_preflight_checks_selected_instance(as_role, comfyui_instance, monkeypatch):
    secret_env = "TEST_COMFYUI_PREFLIGHT_SECRET"
    monkeypatch.setenv(secret_env, "test-token")
    engine_instances.update(comfyui_instance["id"], {"shared_secret_env": secret_env})
    fetch = Mock(return_value={"CheckpointLoaderSimple": {}, "CLIPTextEncode": {}})
    checkpoints = Mock(return_value=["selected.safetensors"])
    monkeypatch.setattr(engines, "_fetch_json", fetch)
    monkeypatch.setattr(engines, "_comfyui_loader_models", checkpoints)
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "old.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "Draw {{prompt}}"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": [{"value": "{{prompt}} {{style}}"}]}},
    }

    response = as_role("editor").post("/api/engines/comfyui/preflight", json={
        "instance_id": comfyui_instance["id"], "workflow_json": json.dumps(workflow),
        "checkpoint": "selected.safetensors",
    })

    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "endpoint": "",
        "display_name": comfyui_instance["display_name"],
        "node_count": 3,
        "placeholders": ["{{prompt}}", "{{style}}"],
        "missing_nodes": [],
        "missing_models": [],
        "error": "",
    }
    headers = {
        "Authorization": "Bearer test-token", "x-shared-secret": "test-token",
        "ngrok-skip-browser-warning": "1",
    }
    endpoint = comfyui_instance["endpoint"]
    fetch.assert_called_once_with(f"{endpoint}/object_info", headers, timeout=5)
    checkpoints.assert_called_once_with(endpoint, headers, 5, "CheckpointLoaderSimple")


def test_comfyui_object_info_recovers_from_timeout(comfyui_instance, monkeypatch):
    paths = []
    payloads = {
        "/object_info": {"CheckpointLoaderSimple": {}},
        "/object_info/CheckpointLoaderSimple": {"CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": [["selected.safetensors"]]}}}},
    }

    def open_model_info(req, *, timeout):
        path = req.selector
        paths.append(path)
        if paths.count(path) == 1:
            raise URLError(socket.timeout("The handshake operation timed out"))
        return io.BytesIO(json.dumps(payloads[path]).encode())

    monkeypatch.setattr(safenet, "safe_urlopen", open_model_info)
    monkeypatch.setattr(engines.time, "sleep", Mock())
    result = engines.comfyui_preflight(
        '{"1":{"class_type":"CheckpointLoaderSimple","inputs":{"ckpt_name":"selected.safetensors"}}}',
        comfyui_instance["id"])
    assert result["ok"], result
    assert paths == [path for path in payloads for _ in range(2)]


def test_comfyui_preflight_reports_missing_nodes_and_models(comfyui_instance, monkeypatch):
    fetch = Mock(return_value={
        "CheckpointLoaderSimple": {},
        "UNETLoader": {"input": {"required": {"unet_name": [["diffusion.safetensors"]]}}},
        "LoraLoader": {"input": {"optional": {"lora_name": ["COMBO", {"options": []}]}}},
        "VAELoader": {"input": {"required": {"vae_name": [["ae.safetensors"]]}}},
    })
    checkpoints = Mock(return_value=["installed.ckpt"])
    monkeypatch.setattr(engines, "_fetch_json", fetch)
    monkeypatch.setattr(engines, "_comfyui_loader_models", checkpoints)
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "missing.ckpt"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "diffusion.safetensors"}},
        "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "missing-lora.safetensors"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "missing-vae.safetensors"}},
        "5": {"class_type": "CustomNode"},
        "6": {"class_type": "CustomNode"},
        "7": {"class_type": "UNETLoader", "inputs": {"unet_name": "missing-unet.safetensors"}},
    }

    body = engines.comfyui_preflight(json.dumps(workflow))

    assert body["endpoint"] == comfyui_instance["endpoint"]
    assert body["ok"] is False
    assert body["missing_nodes"] == ["CustomNode"]
    assert body["missing_models"] == [
        "missing-lora.safetensors", "missing-unet.safetensors", "missing-vae.safetensors", "missing.ckpt",
    ]
    assert body["error"] == ""
    checkpoints.assert_called_once()


@pytest.mark.parametrize(("options", "unets", "missing"), [
    ([["selected.safetensors"]], None, []),
    (["COMBO", {"options": [None, {}, "selected.safetensors"]}], None, []),
    ([[]], None, ["selected.safetensors"]),
    ([[]], ["selected.safetensors"], ["selected.safetensors"]),
])
def test_comfyui_preflight_reuses_checkpoint_options(as_role, comfyui_instance, monkeypatch,
                                                    options, unets, missing):
    endpoint = comfyui_instance["endpoint"]
    requests = []

    def open_comfyui(req, *, timeout):
        requests.append(req.full_url)
        payload = {
            "CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": options}}},
        }
        if unets is not None:
            payload["UNETLoader"] = {"input": {"required": {"unet_name": [unets]}}}
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(safenet, "safe_urlopen", open_comfyui)
    response = as_role("editor").post("/api/engines/comfyui/preflight", json={
        "instance_id": comfyui_instance["id"],
        "workflow_json": '{"1":{"class_type":"CheckpointLoaderSimple","inputs":{"ckpt_name":"old"}}}',
        "checkpoint": "selected.safetensors",
    })
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is (not missing)
    assert response.json()["missing_models"] == missing
    assert requests == [f"{endpoint}/object_info"]


def test_comfyui_preflight_checks_auto_loader_and_skips_custom_placeholders(comfyui_instance, monkeypatch):
    monkeypatch.setattr(engines, "_fetch_json", Mock(return_value={
        "CheckpointLoaderSimple": {},
        "LoraLoader": {"input": {"required": {"lora_name": [[]]}}},
    }))
    checkpoints = Mock(return_value=["auto.ckpt"])
    monkeypatch.setattr(engines, "_comfyui_loader_models", checkpoints)
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "{{checkpoint}}"}},
        "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "loras/{{style}}.safetensors"}},
        "3": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "__AUTO_CHECKPOINT__"}},
    }

    body = engines.comfyui_preflight(json.dumps(workflow), comfyui_instance["id"])

    assert body["ok"] is True
    assert body["placeholders"] == ["{{checkpoint}}", "{{style}}"]
    assert body["missing_models"] == []
    checkpoints.assert_called_once()


@pytest.mark.parametrize("workflow_json,error", [
    ("{", "有效的 JSON"),
    ('{"1": NaN}', "有效的 JSON"),
    ("[]", "节点映射"),
    ('{"1": {}}', "class_type"),
])
def test_comfyui_preflight_rejects_bad_workflows(as_role, monkeypatch, workflow_json, error):
    fetch = Mock()
    monkeypatch.setattr(engines, "_fetch_json", fetch)
    response = as_role("editor").post("/api/engines/comfyui/preflight", json={"workflow_json": workflow_json})

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is False
    assert error in response.json()["error"]
    fetch.assert_not_called()


def test_comfyui_preflight_reports_unreachable_instance(comfyui_instance, monkeypatch):
    monkeypatch.setattr(engines, "_fetch_json", Mock(side_effect=URLError("connection refused")))
    checkpoints = Mock()
    monkeypatch.setattr(engines, "_comfyui_loader_models", checkpoints)

    body = engines.comfyui_preflight('{"1":{"class_type":"KSampler"}}',
                                    comfyui_instance["id"], "model.ckpt")

    assert body["ok"] is False
    assert body["node_count"] == 1
    assert body["endpoint"] == comfyui_instance["endpoint"]
    assert "connection refused" in body["error"]
    checkpoints.assert_not_called()


def test_comfyui_preflight_rejects_unknown_instance(as_role, comfyui_instance, monkeypatch):
    fetch = Mock()
    monkeypatch.setattr(engines, "_fetch_json", fetch)
    response = as_role("editor").post("/api/engines/comfyui/preflight", json={
        "instance_id": 2**63 - 1, "workflow_json": '{"1":{"class_type":"KSampler"}}',
    })

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is False
    assert "不存在" in response.json()["error"]
    fetch.assert_not_called()


def test_comfyui_preflight_reports_checkpoint_lookup_failure(comfyui_instance, monkeypatch):
    monkeypatch.setattr(engines, "_fetch_json", Mock(return_value={"CheckpointLoaderSimple": {}}))
    monkeypatch.setattr(engines, "_comfyui_loader_models", Mock(side_effect=TimeoutError("timed out")))
    workflow = '{"1":{"class_type":"CheckpointLoaderSimple","inputs":{"ckpt_name":"model.ckpt"}}}'

    body = engines.comfyui_preflight(workflow, comfyui_instance["id"])

    assert body["ok"] is False
    assert body["missing_nodes"] == []
    assert body["missing_models"] == []
    assert "timed out" in body["error"]


def test_启用ComfyUI自动出现在可用生图模型中(as_role, comfyui_instance, register_tier):
    c = as_role("editor")

    def options(expanded=True, cap="image"):
        response = c.get("/api/providers/available", params={"include_unregistered": expanded})
        assert response.status_code == 200, response.text
        return [o for o in response.json() if o["provider"] == "comfyui" and o["capability"] == cap]

    assert options(expanded=False) == options()
    video, = options(expanded=False, cap="video")
    assert (video["backend"], video["model"]) == ("local", "comfyui-video")
    option, = options()
    assert (option["capability"], option["backend"], option["model"]) == (
        "image", "local", "comfyui-workflow",
    )
    assert option["health_state"] == "ok"
    assert "ComfyUI 测试节点" in option["health_detail"]
    assert [model["code"] for model in option["models"]] == ["comfyui-workflow"]

    engine_instances.update(comfyui_instance["id"], {"enabled": False})
    assert not options() and not options(cap="video")
    engine_instances.update(comfyui_instance["id"], {"enabled": True})
    reg_id = register_tier("image", "local", "comfyui", "comfyui-workflow")
    assert len(options()) == 1
    model_center.update(reg_id, {"enabled": False})
    assert not options() and options(cap="video")


@pytest.mark.parametrize("asset_image", [False, True], ids=["job", "asset-image"])
def test_启用ComfyUI无需模型登记即可提交(as_role, fresh_project, comfyui_instance, register_tier, asset_image):
    project_id = fresh_project()
    c = as_role("editor")
    if asset_image:
        path = f"/api/projects/{project_id}/asset-generations"
        body = {"operation": "asset_image", "image_prompt": "anime concept art"}
    else:
        path = "/api/jobs"
        body = {"project_id": project_id, "capability": "image", "prompt": "anime concept art"}
    body.update(execution_mode="local", provider_code="comfyui", model_code="comfyui-workflow")

    assert model_center.find_registration("image", "local", "comfyui", "comfyui-workflow") is None
    wrong_model = c.post(path, json={**body, "model_code": "unregistered-model"})
    assert wrong_model.status_code == 422
    bad_params = c.post(path, json={**body, "params": {"steps": 0}})
    assert bad_params.status_code == 422

    accepted = c.post(path, json=body)
    assert accepted.status_code == 202, accepted.text
    job = accepted.json()
    job_repo.request_cancel(job["job_id"] if asset_image else job["id"])
    assert job["model_code"] == "comfyui-workflow"
    assert job["provider_code"] == "comfyui"

    # 使用新意图触发准入校验，避免资产生成的幂等回收。
    engine_instances.update(comfyui_instance["id"], {"enabled": False})
    blocked = c.post(path, json={**body, "idempotency_key": f"comfy-disabled-{project_id}"})
    assert blocked.status_code == 422
    assert "配置并启用 ComfyUI" in blocked.json()["detail"]

    engine_instances.update(comfyui_instance["id"], {"enabled": True})
    register_tier("image", "local", "comfyui", "comfyui-workflow", enabled=False)
    blocked = c.post(path, json={**body, "idempotency_key": f"comfy-model-disabled-{project_id}"})
    assert blocked.status_code == 422
    assert "这条登记已停用" in blocked.json()["detail"]


class LimitedResponse(io.BytesIO):
    """模拟短读，并记录消费者实际读取的字节数。"""

    def __init__(self, body, budget):
        super().__init__(body)
        self.budget = budget
        self.consumed = 0

    def read(self, size=-1):
        assert 0 < size <= self.budget - self.consumed
        chunk = super().read(min(size, 17))
        self.consumed += len(chunk)
        return chunk


@pytest.mark.parametrize("engine", ["draw_things", "ollama", "comfyui"])
def test_probe_rejects_oversized_json(monkeypatch, engine):
    limit = 100
    response = LimitedResponse(b"{}" + b" " * 1000, limit + 1)
    monkeypatch.setattr(engines, "MAX_JSON_BYTES", limit)
    monkeypatch.setattr(safenet, "safe_urlopen", lambda *a, **kw: response)
    assert "上限" in engines._get_info_for(SLOT, engine)["error"]
    assert response.consumed == limit + 1


def test_draw_response_too_large_leaves_no_image(monkeypatch, tmp_path):
    limit = 200
    image = base64.b64encode(b"p" * 64).decode()
    response = LimitedResponse(json.dumps({"images": [image]}).encode() + b" " * 400, limit + 1)
    monkeypatch.setattr(engine_http_run, "MAX_DRAW_RESPONSE_BYTES", limit)
    code, out, receipt = _call_script(monkeypatch, tmp_path, [response])
    assert (code, receipt["error"]) == (1, "response_too_large")
    assert response.consumed == limit + 1
    assert not out.exists()


@pytest.mark.parametrize("options", [[], {}, {"model": ["m.ckpt"]}])
def test_draw_options_shape_at_probe_and_after_generation(monkeypatch, tmp_path, options):
    options_raw = json.dumps(options).encode()
    monkeypatch.setattr(safenet, "safe_urlopen", lambda *a, **kw: io.BytesIO(options_raw))
    assert "error" in engines._get_info_for(SLOT, "draw_things")
    png = b"\x89PNG\r\n\x1a\n" + bytes(64)
    result = json.dumps({"images": [base64.b64encode(png).decode()]}).encode()
    code, out, receipt = _call_script(monkeypatch, tmp_path, [io.BytesIO(result), io.BytesIO(options_raw)])
    assert (code, out.read_bytes(), receipt["engine_model"]) == (0, png, "")


def test_http_protocol_errors_are_reported(monkeypatch, tmp_path):
    from http.client import BadStatusLine, IncompleteRead
    from urllib.error import HTTPError

    class Truncated(io.BytesIO):
        def read(self, size=-1):
            raise IncompleteRead(b"part", 10)

    monkeypatch.setattr(safenet, "safe_urlopen", lambda *a, **kw: Truncated())
    monkeypatch.setattr(engines.time, "sleep", Mock())
    assert "IncompleteRead" in engines._get_info_for(SLOT, "draw_things")["error"]
    code, out, receipt = _call_script(monkeypatch, tmp_path, [Truncated()])
    assert (code, receipt["error"]) == (1, "engine_unreachable")
    assert not out.exists()
    code, _, receipt = _call_script(monkeypatch, tmp_path, transport=Mock(side_effect=HTTPError(
        SLOT, 422, "invalid", {}, Truncated())))
    assert (code, receipt["error"]) == (1, "http_422")

    image = base64.b64encode(b"p" * 64).decode()
    code, _, receipt = _call_script(monkeypatch, tmp_path, transport=Mock(side_effect=[
        io.BytesIO(json.dumps({"images": [image]}).encode()), BadStatusLine("bad status")]))
    assert (code, receipt["engine_model"]) == (0, "")


@pytest.mark.parametrize(("stage", "budget", "error"), [
    ("/object_info/CheckpointLoaderSimple", "MAX_OBJECT_INFO_BYTES", "comfyui_checkpoint_lookup_failed"),
    ("/upload/image", "MAX_JSON_BYTES", "comfyui_upload_failed"),
    ("/prompt", "MAX_JSON_BYTES", "comfyui_submit_failed"),
    ("/history/task", "MAX_HISTORY_BYTES", "comfyui_history_failed"),
])
def test_comfyui_limits_each_json_response(monkeypatch, tmp_path, stage, budget, error):
    limit = 100
    response = LimitedResponse(b"{}" + b" " * 500, limit + 1)
    monkeypatch.setattr(engine_http_run, budget, limit)
    request = {"workflow": {"1": {"class_type": "SaveImage"}}}
    if stage.startswith("/object_info"):
        request["workflow"]["1"] = {"class_type": "CheckpointLoaderSimple", "inputs": {}}
    elif stage == "/upload/image":
        image = tmp_path / "input.png"
        image.write_bytes(b"input")
        request["init_image"] = str(image)
    elif stage.startswith("/history"):
        request["resume_prompt_id"] = "task"

    def open_stage(req, *, timeout):
        assert req.selector == stage
        return response

    monkeypatch.setattr(safenet, "safe_urlopen", open_stage)
    receipt = tmp_path / "receipt.json"
    output = tmp_path / "out.png"
    assert engine_http_run._run_comfyui(request, SLOT, output, receipt) == 1
    assert json.loads(receipt.read_text())["error"] == error
    assert response.consumed == limit + 1
    assert not output.exists()


@pytest.mark.parametrize("status", [[], None, "success", {"status_str": []}, {"completed": "true"}])
def test_comfyui_malformed_history_status_rejects_output(monkeypatch, tmp_path, status):
    history = {"task": {"status": status, "outputs": {"1": {"images": [{"filename": "out.png"}]}}}}
    def history_only(req, *, timeout):
        assert req.selector == "/history/task"
        return io.BytesIO(json.dumps(history).encode())
    monkeypatch.setattr(safenet, "safe_urlopen", history_only)
    receipt = tmp_path / "receipt.json"
    code = engine_http_run._run_comfyui({"resume_prompt_id": "task"}, SLOT, tmp_path / "out.png", receipt)
    data = json.loads(receipt.read_text())
    assert (code, data["error"], data["prompt_id"]) == (1, "comfyui_history_failed", "task")
    assert "status" in data["message"]


def test_comfyui_history_incomplete_read_keeps_original_id(monkeypatch, tmp_path):
    from http.client import IncompleteRead

    opened = Mock(side_effect=IncompleteRead(b"", 12))
    monkeypatch.setattr(safenet, "safe_urlopen", opened)
    monkeypatch.setattr(engine_http_run.time, "sleep", Mock())
    receipt = tmp_path / "receipt.json"
    assert engine_http_run._run_comfyui({"resume_prompt_id": "original"}, SLOT, tmp_path / "out.png", receipt) == 1
    data = json.loads(receipt.read_text())
    assert data["error"] == "comfyui_history_failed" and data["prompt_id"] == "original"
    assert [call.args[0].selector for call in opened.call_args_list] == ["/history/original"] * 5


@pytest.mark.parametrize("queue_state", ["queue_pending", "queue_running", "missing", "unavailable"])
def test_comfyui_resume_checks_queue_before_resubmitting(monkeypatch, tmp_path, queue_state):
    workflow = {"1": {"class_type": "SaveImage"}}
    request = {"workflow": workflow, "resume_prompt_id": "old", "resume_checkpoints": ["old.ckpt"]}
    prompt_id = "new" if queue_state == "missing" else "old"
    queue = {"queue_running": [[1, "other"]], "queue_pending": []}
    if queue_state in queue:
        queue[queue_state].append([2, "old"])
    history = {prompt_id: {"outputs": {"1": {"images": [{"filename": "out.png"}]}}}}
    png = b"\x89PNG\r\n\x1a\n" + bytes(64)
    calls = []

    def open_request(req, *, timeout):
        path = req.selector.split("?")[0]
        calls.append((req.get_method(), path))
        if calls == [("GET", "/history/old")]:
            return io.BytesIO(b"{}")
        if path == "/queue":
            if queue_state == "unavailable":
                raise TimeoutError()
            return io.BytesIO(json.dumps(queue).encode())
        if path == "/prompt":
            assert json.loads(req.data)["prompt"] == workflow
            return io.BytesIO(b'{"prompt_id":"new"}')
        if path == f"/history/{prompt_id}":
            return io.BytesIO(json.dumps(history).encode())
        assert path == "/view"
        return io.BytesIO(png)

    monkeypatch.setattr(safenet, "safe_urlopen", open_request)
    sleep = Mock()
    monkeypatch.setattr(engine_http_run.time, "sleep", sleep)
    receipt = tmp_path / "receipt.json"
    output = tmp_path / "out.png"
    assert engine_http_run._run_comfyui(request, SLOT, output, receipt) == 0
    expected = [("GET", "/history/old"), ("GET", "/queue")]
    if queue_state == "missing":
        expected.append(("POST", "/prompt"))
        sleep.assert_not_called()
    assert calls == expected + [("GET", f"/history/{prompt_id}"), ("GET", "/view")]
    data = json.loads(receipt.read_text())
    assert data["prompt_id"] == prompt_id
    assert data["checkpoints"] == ([] if queue_state == "missing" else ["old.ckpt"])
    assert output.read_bytes() == png


def test_comfyui_resume_lost_without_workflow(monkeypatch, tmp_path):
    opened = Mock(side_effect=[
        io.BytesIO(b"{}"), io.BytesIO(b'{"queue_running":[],"queue_pending":[]}')])
    monkeypatch.setattr(safenet, "safe_urlopen", opened)
    receipt = tmp_path / "receipt.json"
    assert engine_http_run._run_comfyui({"resume_prompt_id": "old"}, SLOT, tmp_path / "out.png", receipt) == 1
    data = json.loads(receipt.read_text())
    assert data["error"] == "comfyui_resume_lost"
    assert data["message"] == "原 ComfyUI 任务已不在队列或历史中，请重新发起生成"


def test_comfyui_unet_loader_priority():
    names = ["other.safetensors"]
    for checkpoint in (
        "flux-kontext", "flux-2-klein", "flux-2-klein-4b", "qwen_image_2.1",
        "qwen_image_2.1_turbo", "flux3-image-klein", "flux-3-image-klein",
    ):
        name = f"{checkpoint}.safetensors"
        names.append(name)
        assert engine_http_run._comfyui_pick_model(names, "UNETLoader") == name


def test_comfyui_mixed_workflow_selects_once_per_loader(tmp_path, monkeypatch):
    from runners_pkg.image import _comfyui_workflow_payload

    fields = {"UNETLoader": "unet_name", "CheckpointLoaderSimple": "ckpt_name"}
    installed = {"UNETLoader": ["other", "flux-kontext"], "CheckpointLoaderSimple": ["anime.ckpt"]}
    graph = {str(i): {"class_type": loader, "inputs": {fields[loader]: "{{checkpoint}}"}}
             for i, loader in enumerate(list(fields) * 2)}
    workflow = _comfyui_workflow_payload("p", {"workflow_json": json.dumps(graph)})
    paths = []
    def open_models(req, *, timeout):
        paths.append(req.selector)
        if req.selector == "/prompt":
            submitted = json.loads(req.data)["prompt"]
            for node in submitted.values():
                loader = node["class_type"]
                assert node["inputs"][fields[loader]] == installed[loader][-1]
            return io.BytesIO(b'{"prompt_id":"task"}')
        loader = req.selector.rsplit("/", 1)[1]
        spec = ["COMBO", {"options": installed[loader]}]
        return io.BytesIO(json.dumps({loader: {"input": {"required": {fields[loader]: spec}}}}).encode())

    monkeypatch.setattr(safenet, "safe_urlopen", open_models)
    assert engine_http_run._submit_comfyui({}, workflow, SLOT, tmp_path / "receipt.json", {}, 5) == (
        "task", ["flux-kontext", "anime.ckpt"])
    assert paths == ["/object_info/UNETLoader", "/object_info/CheckpointLoaderSimple", "/prompt"]


@pytest.mark.parametrize(("checkpoint", "available", "missing"), [
    ("kontext", ["kontext"], []),
    ("anime.ckpt", ["kontext"], ["anime.ckpt"]),
    ("", [], ["UNETLoader.unet_name"]),
])
def test_preflight_unet_placeholder_uses_unet_inventory(monkeypatch, comfyui_instance, checkpoint, available, missing):
    object_info = {"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["anime.ckpt"]]}}},
                   "UNETLoader": {}}
    monkeypatch.setattr(engines, "_fetch_json", Mock(return_value=object_info))
    lookup = Mock(return_value=available)
    monkeypatch.setattr(engines, "_comfyui_loader_models", lookup)
    workflow = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "{{checkpoint}}"}}}
    result = engines.comfyui_preflight(json.dumps(workflow), comfyui_instance["id"], checkpoint)
    assert result["missing_models"] == missing and result["ok"] == (not missing)
    assert lookup.call_args.args[-1] == "UNETLoader"


def test_comfyui_upload_retries_transient_ssl_error_up_to_3_times(monkeypatch, tmp_path):
    import engine_http_run

    img = tmp_path / "ref.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    attempts = 0

    def flaky_urlopen(req, *, timeout):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise URLError(ssl.SSLError("[SYS] unknown error (_ssl.c:2570)"))
        return io.BytesIO(json.dumps({"name": "ref-uploaded.png"}).encode())

    monkeypatch.setattr(engine_http_run.safenet, "check_url", lambda url: None)
    monkeypatch.setattr(engine_http_run.safenet, "safe_urlopen", flaky_urlopen)
    monkeypatch.setattr(engine_http_run.time, "sleep", Mock())

    name = engine_http_run._comfyui_upload_image("https://example.ngrok-free.dev", img, {}, 30)
    assert name == "ref-uploaded.png"
    assert attempts == 3


def test_gpu_config_create_and_patch(as_role):
    client = as_role("admin")
    initial = dict(cloud_provider="runpod", gpu_name="A100", vram_gb=80,
                   hourly_price_micros=1_250_000, currency="USD",
                   external_instance_id="pod-12", idle_stop_minutes=15)
    updated = dict(cloud_provider="autodl", gpu_name="L4", vram_gb=24,
                   hourly_price_micros=0, currency="CNY",
                   external_instance_id="gpu-34", idle_stop_minutes=30)
    response = client.post("/api/engines", json={
        "engine_code": "comfyui", "endpoint": SLOT, "enabled": False, **initial})
    assert response.status_code == 201, response.text
    instance_id = response.json()["id"]

    def read_config():
        items = client.get("/api/engines").json()["items"]
        item = next(item for item in items if item["id"] == instance_id)
        return {key: item[key] for key in initial}

    try:
        assert read_config() == initial
        path = f"/api/engines/{instance_id}"
        assert client.patch(path, json=updated).status_code == 200
        assert read_config() == updated
        cleared = dict(vram_gb=None, hourly_price_micros=None, idle_stop_minutes=None)
        assert client.patch(path, json=cleared).status_code == 200
        assert read_config() == {**updated, **cleared}
    finally:
        engine_instances.delete(instance_id)


@pytest.mark.parametrize("key,value", [
    ("cloud_provider", "unknown"), ("currency", "EUR"), ("vram_gb", 0),
    ("idle_stop_minutes", -1), ("hourly_price_micros", -1), ("vram_gb", True),
    ("idle_stop_minutes", 1.5), ("hourly_price_micros", 2**63),
    ("gpu_name", None), ("external_instance_id", None),
])
def test_gpu_config_invalid_returns_422(as_role, comfyui_instance, key, value):
    client = as_role("admin")
    bad = {key: value}
    created = client.post("/api/engines", json={
        "engine_code": "comfyui", "endpoint": SLOT, "enabled": False, **bad})
    patched = client.patch(f"/api/engines/{comfyui_instance['id']}", json=bad)
    assert created.status_code == patched.status_code == 422
    assert key in created.text and key in patched.text


def test_job_detail_gpu_rental_cost(as_role, fresh_project, comfyui_instance):
    from db import get_conn

    iid = comfyui_instance["id"]
    engine_instances.update(iid, {"hourly_price_micros": 1_000_000,
                                  "currency": "USD", "gpu_name": "L4"})
    job = job_repo.create({
        "project_id": fresh_project(), "capability": "image", "kind": "image",
        "execution_mode": "local", "provider_code": "comfyui", "model_code": "comfyui-workflow",
        "engine_instance_id": iid, "adapter_version": "test", "prompt_snapshot": "test"})
    path = f"/api/jobs/{job['id']}"
    client = as_role("admin")

    def detail():
        response = client.get(path)
        assert response.status_code == 200, response.text
        return response.json()

    assert detail()["rental_cost_micros"] is None
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='succeeded', started_at=?, finished_at=? WHERE id=?",
                     ("2026-01-01 10:00:00", "2026-01-01 10:00:05", job["id"]))
    result = detail()
    assert result["rental_cost_micros"] == 1389
    assert result["rental_hourly_price_micros"] == 1_000_000
    assert (result["rental_currency"], result["rental_gpu_name"]) == ("USD", "L4")
    assert result["cost_micros"] == job["cost_micros"]
    assert result["billable_status"] == "not_billable"

    with get_conn() as conn:
        conn.execute("UPDATE job SET finished_at='2026-01-01 09:59:59' WHERE id=?", (job["id"],))
    assert detail()["rental_cost_micros"] == 0
    engine_instances.update(iid, {"hourly_price_micros": 0})
    assert detail()["rental_cost_micros"] is None


def test_comfyui_resume_allows_resubmit_when_old_instance_gone(as_role, fresh_project):
    from db import transaction
    from repositories.jobs import jobs
    from runners_pkg.image import _comfyui_resume

    project_id = fresh_project()
    with transaction() as conn:
        conn.execute(
            "INSERT INTO engine_instance (id, engine_code, display_name, connection_type, endpoint, enabled) "
            "VALUES (911, 'comfyui', '旧节点', 'local_http', 'https://old.example', 1)"
        )
        conn.execute(
            "INSERT INTO engine_instance (id, engine_code, display_name, connection_type, endpoint, enabled) "
            "VALUES (912, 'comfyui', '新节点', 'local_http', 'https://new.example', 1)"
        )
        p = conn.execute(
            "INSERT INTO job (project_id, capability, kind, execution_mode, provider_code, model_code, "
            "prompt_snapshot, params_json, status, created_by, engine_instance_id) "
            "VALUES (?, 'image', 'image', 'local', 'comfyui', 'comfyui-workflow', 'p', '{}', 'failed', ?, 911)",
            (project_id, as_role.id("editor")),
        ).lastrowid
        conn.execute("UPDATE engine_instance SET enabled = 0 WHERE id = 911")
        c = conn.execute(
            "INSERT INTO job (project_id, capability, kind, execution_mode, provider_code, model_code, "
            "prompt_snapshot, params_json, status, created_by, engine_instance_id, retry_of_job_id) "
            "VALUES (?, 'image', 'image', 'local', 'comfyui', 'comfyui-workflow', 'p', '{}', 'queued', ?, 912, ?)",
            (project_id, as_role.id("editor"), p),
        ).lastrowid

        assert _comfyui_resume(jobs.get(c), "https://new.example") == {}
        # 事务内仓储共用同一连接，不把启用的测试节点和排队作业留给后续用例。
        conn.rollback()


def test_comfy_roles_and_upstream_redaction(as_role, comfyui_instance, monkeypatch):
    endpoint = comfyui_instance["endpoint"]
    iid = comfyui_instance["id"]
    calls = []

    def offline(*args, **kwargs):
        calls.append(True)
        raise OSError(f"{endpoint}/private?secret=never-public")

    monkeypatch.setattr(engines, "_comfyui_loader_models", offline)
    monkeypatch.setattr(engines, "_fetch_json", offline)
    for role in ("viewer", "editor", "admin"):
        c = as_role(role)
        base = "/api/engines/comfyui/"
        results = [
            c.get(base + "instances"),
            c.get(base + f"checkpoints?instance_id={iid}"),
            c.post(base + "preflight", json={"workflow_json": '{"1":{"class_type":"SaveImage"}}',
                                            "instance_id": iid}),
        ]
        if role == "viewer":
            assert [r.status_code for r in results] == [403] * 3 and not calls
            continue
        assert [r.status_code for r in results] == [200] * 3
        for r in results:
            assert "never-public" not in r.text
            assert (endpoint in r.text) == (role == "admin")
        assert any(row["id"] == iid for row in results[0].json())
        assert all("查询失败" in r.json()["error"] for r in results[1:])
    assert len(calls) == 4
