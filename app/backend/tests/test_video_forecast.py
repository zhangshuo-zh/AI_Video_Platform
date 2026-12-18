"""按相同规格预测与对账。合成、失败和取消仍记账，不能降低成功生成的平均耗时。"""
import json

from db import get_conn
from repositories.jobs import jobs
from services.production_pkg import forecast, production_cost
from test_model_center import clean_registrations  # noqa: F401
from test_production_cost import _job, scene as scene
from test_segment_generation import draft as draft
from test_shot_media import has_media


def sample(scene, ms, frames=65, **overrides):
    fields = dict(provider_code="mlx-video", model_code="test-i2v", elapsed_ms=ms,
                  params_json=json.dumps(dict(width=640, height=384, frames=frames)))
    return _job(scene, **{**fields, **overrides})


def test_success_only_and_minimum(scene, as_role):
    client, pid, _, _, _ = scene
    url = f"/api/projects/{pid}/video-forecast"
    assert as_role("outsider").get(url).status_code == 404
    sample(scene, 20000)
    for status in ("failed", "cancelled", "needs_attention", "running"):
        sample(scene, 5, status=status)
    for provider in ("local-import", "ffmpeg", "mock"):
        sample(scene, 15, provider_code=provider)
    sample(scene, 0)
    assert forecast.schedule(pid, 3)["minutes"] is None
    sample(scene, 40_000)
    plan = forecast.schedule(pid, 3)
    assert plan["sample_jobs"] == 2 and plan["avg_ms_per_shot"] == 30000
    assert plan["minutes"] == 1.5
    public = client.get(f"/api/projects/{pid}/production").json()["stats"]["estimate"]
    assert public["minimum"] == 2 and public["groups"][0]["ms"] == 30_000
    assert "cost_micros" not in public["groups"][0]
    assert client.get(url).json()["groups"][0]["cost_micros"] is None
    assert client.get(url + "?hourly_rate=-1").status_code == 422
    group, = client.get(url + "?hourly_rate=1.58").json()["groups"]
    assert group["cost_micros"] == 13167 and group["basis"] == "manual"


def test_split_specs_and_duplicate_receipts(scene):
    _, pid, _, sid, _ = scene
    sample(scene, 10_000)
    sample(scene, 20_000, frames=25)
    sample(scene, 30_000, params_json='{"width":1280,"height":720,"frames":65}')
    sample(scene, 10_000, model_code="other")
    sample(scene, 50_000, shot_id=None, segment_source_json=json.dumps({"shot_id": sid}))
    sample(scene, 50_000, model_code="segment-splice-v1", provider_code="ffmpeg",
           params_json='{"width":640,"height":384,"frame_count":65}')
    fields = dict(execution_mode="cloud", currency="USD", actual_cost_micros=120)
    sample(scene, 20_000, provider_request_id="first", **fields)
    sample(scene, 20_000, provider_request_id="first", **fields)
    sample(scene, 40_000, provider_request_id="other", **fields)
    plan = forecast.schedule(pid, 4)
    assert plan["minutes"] is None and plan["sample_jobs"] == 6
    assert len(plan["groups"]) == 5
    groups = forecast.options(pid)["groups"]
    assert len(groups) == 7
    cloud, = [g for g in groups if g["mode"] == "cloud"]
    assert cloud["n"] == 2 and cloud["ms"] == 30_000 and cloud["cost_micros"] == 120
    assert all(g["ms"] is None for g in groups if g["mode"] == "local")


def test_cloud_price_requires_consistent_currency_and_basis(scene):
    _, pid, _, _, _ = scene
    fields = dict(execution_mode="cloud", cost_micros=400, billable_status="pending_reconciliation")
    for _ in range(2):
        sample(scene, 10_000, currency="USD", **fields)
    group, = forecast.options(pid, 2)["groups"]
    assert (group["cost_micros"], group["currency"], group["basis"]) == (400, "USD", "quoted")
    sample(scene, 10_000, currency="CNY", **fields)
    group, = forecast.options(pid, 2)["groups"]
    assert group["cost_micros"] is None and group["ms"] == 10_000


def test_confirmed_cost_only_compares_same_currency(scene):
    _, pid, eid, sid, _ = scene
    base = dict(project_id=pid, shot_id=sid, execution_mode="cloud", cost_micros=20,
                params={}, currency="CNY")
    saved = forecast.freeze(base)
    for currency in ("CNY", "USD"):
        sample(scene, 12, forecast_json=saved, execution_mode="cloud", currency=currency, actual_cost_micros=35)
    sample(scene, 12, forecast_json=saved, execution_mode="cloud", currency="CNY", cost_micros=20,
           billable_status="pending_reconciliation")
    rows = production_cost.calculate(pid, eid, None, None)["rows"]
    assert [r["forecast"].get("delta_micros") for r in rows] == [None, None, 15]


@has_media
def test_segment_forecast_is_frozen_before_worker_result(draft):
    client, body = draft
    for n in range(3):
        result = client.post("/api/jobs", json=dict(body, idempotency_key=f"f-{n}"))
        assert result.status_code == 202, result.text
        jid = result.json()["id"]
        with get_conn() as conn:
            conn.execute("UPDATE job SET status='succeeded',elapsed_ms=? WHERE id=?", (1000 * (n + 1), jid))
    saved = json.loads(jobs.get(jid)["forecast_json"])
    assert saved["ms"] == 1500 and saved["n"] == 2 and saved["operation"] == "segment"
    rows = production_cost.calculate(body["project_id"], body["episode_id"], None, None)["rows"]
    actual = next(r for r in rows if r["job_id"] == jid)
    assert actual["forecast"]["delta_us"] == 1_500_000
