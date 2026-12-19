"""W08：成本账的四条硬口径。

  * 云端任务必须先确认量 × 价，金额由服务端算；
  * 失败不默认把成本清零；
  * 多币种分开汇总，绝不跨币种相加；
  * 重试新建一行、原行成本不动；本地作业记机时。

这里不跑模型：成本是 Job 的属性，用仓储层直接造"已失败/已成功"的行，
比让 worker 假装调云端更接近要验的东西。
"""
import worker
from db import get_conn
from repositories.jobs import jobs


def test_损坏的资源字段只缺失该行资源样本(as_role, fresh_project):
    project = fresh_project()
    with get_conn() as conn:
        for elapsed, raw in (
            (300, "{bad"),
            (None, '{"wall_ms":250,"cpu_ms":50,"max_rss_kb":100,"adapter_metrics":{"prompt_encode_s":0.25}}'),
            (100, '{"cpu_ms":{},"max_rss_kb":"bad","adapter_metrics":{"prompt_encode_s":"invalid"}}'),
        ):
            conn.execute(
                """INSERT INTO job (project_id, capability, kind, execution_mode, provider_code, model_code,
                                     status, elapsed_ms, resources_json)
                   VALUES (?, 'image', 'image', 'local', 'mflux', 'test', 'succeeded', ?, ?)""",
                (project, elapsed, raw))
    response = as_role("admin").get("/api/jobs/costs", params={"project_id": project})
    assert response.status_code == 200, response.text
    assert response.json()["local"] == {"jobs": 3, "elapsed_ms": 650, "cpu_ms": 50, "max_rss_kb": 100}
    assert jobs.cost_summary([project])["local_encodes"] == [0.25]


def _put_video(c, local=None, cloud=None):
    rows = c.get("/api/providers").json()
    body = []
    for r in rows:
        item = {k: r[k] for k in ("id", "provider", "model", "enabled", "is_default")}
        item["key_env"] = r["key_env_custom"]
        item["notes"] = r["notes"]
        if r["capability"] == "video" and r["backend"] == "local" and local:
            item.update(local)
        if r["capability"] == "video" and r["backend"] == "cloud" and cloud:
            item.update(cloud)
        body.append(item)
    resp = c.put("/api/providers", json=body)
    assert resp.status_code == 200, resp.text


def _cloud_video(c, project_id, **kw):
    body = {
        "project_id": project_id, "capability": "video", "prompt": "云端一镜",
        "provider_code": "wan", "model_code": "wan2.7-t2v",
        "execution_mode": "cloud", "params": {},
        "user_confirmed_cloud": True,
        "estimate": {"quantity": 2.5, "unit": "second",
                     "unit_price_micros": 1_200_001,
                     "currency": "CNY", "source": "供应商官网 2026-11-01"},
    }
    body.update(kw)
    return c.post("/api/jobs", json=body)


def _make_job(project_id, **over):
    data = {
        "project_id": project_id, "capability": "video", "kind": "video_cloud",
        "execution_mode": "cloud", "provider_code": "wan", "model_code": "wan2.7-t2v",
        "adapter_version": "test", "prompt_snapshot": "成本测试",
        "params": {}, "input_refs": [], "created_by": None,
        "quantity": 4.0, "unit": "second", "unit_price_micros": 1_000_000,
        "cost_micros": 4_000_000, "currency": "CNY",
        "pricing_snapshot": {"source": "测试"}, "billable_status": "pending_reconciliation",
    }
    data.update(over)
    return jobs.create(data)


def test_云端必须先确认量价_金额由服务端算(as_role, provider_state, clean_queue,
                                  fresh_project, register_tier):
    pid = fresh_project()
    admin = as_role("admin")
    _put_video(admin, cloud={"provider": "wan", "model": "wan2.7-t2v", "enabled": True})
    register_tier("video", "cloud", "wan", "wan2.7-t2v")
    c = as_role("editor")

    # 只勾确认、不给量价：不落库
    no_price = _cloud_video(c, pid, estimate=None)
    assert no_price.status_code == 422
    assert "预计成本" in no_price.json()["detail"]

    # 只给量价、不勾确认：同样不落库（顺序上先问确认）
    unconfirmed = _cloud_video(c, pid, user_confirmed_cloud=False)
    assert unconfirmed.status_code == 422
    assert "确认" in unconfirmed.json()["detail"]

    # 2.5 × 1,200,001 = 3,000,002.5 → half-up 到 3,000,003 micros
    ok = _cloud_video(c, pid)
    assert ok.status_code == 202, ok.text
    data = ok.json()
    assert data["cost_micros"] == 3_000_003
    assert data["currency"] == "CNY"
    assert data["billable_status"] == "pending_reconciliation"

    detail = c.get(f"/api/jobs/{data['id']}").json()
    assert detail["pricing_snapshot"]["unit_price_micros"] == 1_200_001
    assert detail["pricing_snapshot"]["source"].startswith("供应商官网")
    assert detail["pricing_snapshot"]["quantity"] == "2.5"


def test_本地作业不收预计成本(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    c = as_role("editor")
    r = c.post("/api/jobs", json={
        "project_id": pid, "capability": "video", "prompt": "本地",
        "provider_code": "mock", "model_code": "mock-1",
        "execution_mode": "local", "params": {"sleep": 0.0},
        "estimate": {"quantity": 1, "unit": "request", "unit_price_micros": 1,
                     "currency": "CNY", "source": "不该出现"},
    })
    assert r.status_code == 422
    assert "本地作业不计费" in r.json()["detail"]


def test_失败不把成本清零_重试原行不动(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    job = _make_job(pid)
    claimed = jobs.claim_next("cost-worker", 60)
    assert claimed is not None and claimed["id"] == job["id"]
    jobs.fail(job["id"], "cost-worker", "provider_error", "供应商 500", elapsed_ms=900)

    row = jobs.get(job["id"])
    assert row["status"] == "failed"
    assert row["cost_micros"] == 4_000_000          # 失败不归零
    assert row["billable_status"] == "pending_reconciliation"

    new = jobs.retry(row, None)
    assert new["id"] != row["id"]
    assert new["retry_of_job_id"] == row["id"]
    assert new["cost_micros"] == 4_000_000          # 重试继承同一份计价快照
    assert new["billable_status"] == "pending_reconciliation"
    assert jobs.get(job["id"])["cost_micros"] == 4_000_000   # 原行仍不动


def test_多币种分开汇总_不跨币种相加(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    _make_job(pid, cost_micros=4_000_000, currency="CNY")
    _make_job(pid, cost_micros=2_500_000, currency="CNY")
    _make_job(pid, cost_micros=1_500_000, currency="USD")
    # 排队中取消的云端作业：量价还在详情里，但不进金额
    cancelled = _make_job(pid)
    assert jobs.request_cancel(cancelled["id"])["billable_status"] == "not_billable"

    c = as_role("editor")
    data = c.get(f"/api/jobs/costs?project_id={pid}").json()
    buckets = {b["currency"]: b for b in data["currencies"]}
    assert set(buckets) == {"CNY", "USD"}
    assert buckets["CNY"]["total_micros"] == 6_500_000
    assert buckets["CNY"]["jobs"] == 2
    assert buckets["USD"]["total_micros"] == 1_500_000
    assert buckets["USD"]["jobs"] == 1
    assert data["total_jobs"] == 4


def test_排队取消不计费但不抹掉当初的预计(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    job = _make_job(pid)
    updated = jobs.request_cancel(job["id"])
    assert updated["status"] == "cancelled"
    assert updated["billable_status"] == "not_billable"
    assert updated["cost_micros"] == 4_000_000      # 详情里仍看得见预计
    c = as_role("editor")
    data = c.get(f"/api/jobs/costs?project_id={pid}").json()
    assert data["currencies"] == []                  # 但账上为 0


def test_本地作业记录耗时与资源(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    c = as_role("editor")
    r = c.post("/api/jobs", json={
        "project_id": pid, "capability": "video", "prompt": "本地机时",
        "provider_code": "mock", "model_code": "mock-1",
        "execution_mode": "local", "params": {"sleep": 0.05},
    })
    assert r.status_code == 202, r.text
    assert worker.run_once("cost-worker") is not None

    detail = c.get(f"/api/jobs/{r.json()['id']}").json()
    assert detail["status"] == "succeeded"
    assert detail["elapsed_ms"] is not None and detail["elapsed_ms"] >= 0
    res = detail["resources"]
    assert res["wall_ms"] >= 0
    assert res["cpu_ms"] >= 0
    assert res["max_rss_kb"] > 0
    # macOS 的 ru_maxrss 是字节、Linux 是 KB；归一后一个 worker 不可能报到
    # 千万 KB（10GB）以上。这条挡住"把字节当 KB 存、界面显示 21344 MB"的回归。
    assert res["max_rss_kb"] < 10_000_000
    assert detail["billable_status"] == "not_billable"

    data = c.get(f"/api/jobs/costs?project_id={pid}").json()
    assert data["local"]["jobs"] == 1
    assert data["local"]["elapsed_ms"] >= 0
    assert data["local"]["max_rss_kb"] > 0
    assert data["currencies"] == []


def test_项目中心只带只读累计(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    _make_job(pid, cost_micros=4_000_000, currency="CNY")
    c = as_role("editor")
    me = c.get("/api/projects").json()
    row = next(p for p in me if p["id"] == pid)
    assert row["costs"][0]["currency"] == "CNY"
    assert row["costs"][0]["total_micros"] == 4_000_000
    assert row["costs"][0]["pending"] == 1


def _check_currency_views(client, project_id, expected, unpriced=0):
    """核对工作台、成本账、项目列表和看板四个真正的 HTTP 入口。"""
    path = f"/api/projects/{project_id}"
    response = client.get(path + "/production")
    assert response.status_code == 200, response.text
    data = response.json()
    money = data["stats"]["money"]
    assert money["by_currency"] == {k: round(v / 1_000_000, 4) for k, v in expected.items()}
    assert all(type(x) in (float, int) for x in money["by_currency"].values())
    assert money["unpriced_cloud"] == unpriced
    assert "stages" in data["board"] and "next_tasks" in data["board"]
    ledger = client.get("/api/jobs/costs", params={"project_id": project_id}).json()
    assert ledger["unpriced_jobs"] == unpriced
    assert {x["currency"]: x["total_micros"] for x in ledger["currencies"]} == expected
    project = next(p for p in client.get("/api/projects").json() if p["id"] == project_id)
    assert {x["currency"]: x["total_micros"] for x in project["costs"]} == expected
    dashboard = client.get(path + "/dashboard").json()
    assert {x["currency"]: x["micros"] for x in dashboard["costs"]} == expected
    return ledger


def test_工作台多币种跨能力已核价与待核对只汇总本项目(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    _make_job(pid, currency="CNY", cost_micros=300_000, billable_status="known")
    _make_job(pid, currency="CNY", cost_micros=3_702_000, capability="image")
    _make_job(pid, currency="USD", cost_micros=67_000, billable_status="known")
    _make_job(pid, currency="USD", cost_micros=6_309_000)
    _make_job(fresh_project(), currency="USD", cost_micros=987_654)
    _make_job(pid, currency=None, cost_micros=None)
    jobs.request_cancel(_make_job(pid)["id"])
    ledger = _check_currency_views(as_role("editor"), pid, {"CNY": 4_002_000, "USD": 6_376_000}, unpriced=1)
    assert [(c["currency"], c["known"], c["pending"]) for c in ledger["currencies"]] == [
        ("CNY", 1, 1), ("USD", 1, 1)]
    assert {r["capability"]: r["total_micros"] for r in ledger["currencies"][0]["by_capability"]} == {
        "video": 300_000, "image": 3_702_000}


def test_工作台同一币种先累计再取四位小数(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    _make_job(pid, currency="USD", cost_micros=33_749, billable_status="known")
    _make_job(pid, currency="USD", cost_micros=33_749)
    _check_currency_views(as_role("editor"), pid, {"USD": 67_498})


def test_工作台区分零元未定价与无作业(as_role, clean_queue, fresh_project):
    pid = fresh_project()
    client = as_role("editor")
    _check_currency_views(client, pid, {})
    _make_job(pid, currency="CNY", cost_micros=None)
    _check_currency_views(client, pid, {}, unpriced=1)
    _make_job(pid, currency="CNY", cost_micros=0, billable_status="known")
    _check_currency_views(client, pid, {"CNY": 0}, unpriced=1)


def test_工作台币种对应数值的接口契约():
    from models import ProjectProductionOut

    schema = ProjectProductionOut.model_json_schema()["$defs"]["ProductionMoney"]
    assert schema["properties"]["by_currency"]["additionalProperties"]["type"] == "number"


def test_工作台轻量读保留项目范围与计费明细但跳过资源解析(clean_queue, fresh_project, monkeypatch):
    from repositories.jobs_parts import cost

    pid = fresh_project()
    _make_job(pid, currency="CNY", cost_micros=1_250_000)
    _make_job(pid, currency=None, cost_micros=None)
    _make_job(fresh_project(), currency="USD")
    full = jobs.cost_summary([pid])

    def unexpected(_key):
        raise AssertionError("金额读取不需要解析本地资源")

    monkeypatch.setattr(cost, "_resource_number", unexpected)
    assert jobs.billing_summary([pid]) == {"rows": full["rows"], "unpriced": 1,
                                            "pending_cloud": 2, "result_attention": 0}
    assert jobs.billing_summary([]) == {"rows": [], "unpriced": 0,
                                        "pending_cloud": 0, "result_attention": 0}




def test_实际金额替代预估且保留零额与微额(as_role, clean_queue, fresh_project):
    pid = fresh_project("editor")
    for currency, actual in (("CNY", 0), ("USD", 1), ("EUR", 4300123)):
        job = _make_job(pid, currency=currency)
        with get_conn() as conn:
            conn.execute("UPDATE job SET status='succeeded',billable_status='known',"
                         "actual_cost_micros=? WHERE id=?", (actual, job["id"]))
    client = as_role("editor")
    expected = {"CNY": 0, "USD": 1, "EUR": 4300123}
    _check_currency_views(client, pid, expected)
    assert client.get(f"/api/projects/{pid}/production").json()["stats"]["money"][
        "by_currency_micros"] == expected
    assert jobs.get(job["id"])["cost_micros"] == 4000000
    with get_conn() as conn:
        conn.execute("UPDATE job SET billable_status='pending_reconciliation' WHERE id=?", (job["id"],))
    split = client.get(f"/api/projects/{pid}/production").json()["stats"]["money"]
    assert split["by_currency_micros"] == expected
    assert split["known_micros"] == {"CNY": 0, "USD": 1}
    assert split["pending_micros"] == {"EUR": 4300123}


def test_抽屉重试预览不混币不把缺价改零(clean_queue, fresh_project):
    import services

    pid = fresh_project()
    a, b, c = (_make_job(pid, currency=cur, cost_micros=amount)
               for cur, amount in [("CNY", 333), ("USD", 7), ("USD", None)])
    with get_conn() as conn:
        for parent, child in ((a, b), (b, c)):
            conn.execute("UPDATE job SET superseded_by_job_id=? WHERE id=?", (child["id"], parent["id"]))
            conn.execute("UPDATE job SET retry_of_job_id=? WHERE id=?", (parent["id"], child["id"]))
        conn.execute("UPDATE job SET billable_status='known',actual_cost_micros=0 WHERE id=?", (a["id"],))
    data = services.retry_preview(c["id"])
    assert data["chain"][-1]["cost_micros"] is None
    assert data["chain"][0]["actual_cost_micros"] == 0
    assert data["chain_by_currency"] == {"CNY": 0, "USD": 7}
    assert data["chain_total_micros"] is None
    assert data["chain_unpriced"] == 1
    assert data["chain_pending"] == 2


def test_通知仅打开时读取本人可见三项分别计数(as_role, clean_queue, fresh_project):
    pid = fresh_project("editor")
    other = fresh_project("admin")
    client, admin = as_role("editor"), as_role("admin")
    url = "/api/notifications?include_job_summary=true"
    def current(actor):
        return actor.get(url).json()["job_counts"]
    initial = current(client)
    whole = current(admin)
    _make_job(other, currency=None)
    _make_job(pid)
    missing = _make_job(pid, cost_micros=None)
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='needs_attention' WHERE id=?", (missing["id"],))
    counts = {"result_attention": 1, "pending_cloud": 2, "unpriced": 1}
    assert client.get("/api/notifications").json().get("job_counts") is None
    assert current(client) == {k: initial[k] + v for k, v in counts.items()}
    assert client.get(url + "&unread_only=true").json().get("job_counts") is None
    assert jobs.billing_counts([pid]) == counts
    assert jobs.billing_counts([]) == dict.fromkeys(counts, 0)
    ledger = client.get(f"/api/jobs/costs?project_id={pid}").json()
    assert (ledger["result_attention"], ledger["pending_cloud"], ledger["unpriced_jobs"]) == (1, 2, 1)
    assert ledger["currencies"][0]["pending"] == 1
    added = {"result_attention": 1, "pending_cloud": 3, "unpriced": 2}
    assert current(admin) == {k: whole[k] + v for k, v in added.items()}
