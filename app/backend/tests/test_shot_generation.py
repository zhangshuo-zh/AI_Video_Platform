"""从镜头硬约束到实际计量。隔离数据库，不访问引擎。"""
import json

import pytest

import comfy_meter as monitor
from repositories.engine_instances import engine_instances
from shot_generation import measurements, recommend
from tests.test_production_cost import _job, scene  # noqa: F401


@pytest.mark.parametrize("summary,last,kind", [
    ("岑听澜右手解下潮汐盘，翻转手腕", "end.png", "contact"),
    ("雨夜紫衣女子冷笑着反问", "", "dialogue"),
    ("雨夜双人交锋，剑刃格挡", "", "action"),
    ("无对白，海岸慢慢推镜", "", "scene"),
    ("雨中对白", "end.png", "anchors"),
])
def test_video_plan(summary, last, kind):
    plan = recommend(dict(summary=summary, duration=2, first_frame_image="a.png", last_frame_image=last))
    assert plan["ready"] and plan["kind"] == kind
    wan = kind in ("anchors", "contact", "action")
    assert plan["workflow"] == ("wan-i2v" if wan else "ltx-av")
    assert plan["params"]["frames"] == (33 if wan else 49)
    assert plan["params"].get("last_frame_image", "") == last
    if kind == "action":
        assert "Qwen" in plan["notes"][0]


def test_dialogue_and_limits():
    shot = dict(summary="两人对视", duration=3.7)
    audio = [dict(kind="dialogue", text="就凭你？"), dict(kind="narration", text="旁白")]
    p = recommend(shot, audio)
    assert not p["ready"] and p["params"]["frames"] == 89
    assert "就凭你" in p["prompt"] and "旁白" not in p["prompt"]
    assert recommend(dict(shot, summary="无对白"), audio)["kind"] == "scene"
    assert not recommend(dict(shot, first_frame_image="a.png", duration=60))["ready"]
    assert recommend(dict(shot, aspect="9:16"), audio)["params"]["width"] == 432


def test_monitor_only_running_prompt(monkeypatch):
    meter = monitor.Meter()
    queue = {"queue_running": [[42, "other"]]}
    gpu = dict(type="cuda", name="card", vram_total=120, vram_free=200)
    replies = {"/queue": queue}
    monkeypatch.setattr(monitor, "_get", lambda url, _: replies[url])
    meter.sample("", {}, "ours")
    assert not meter.gpu
    queue["queue_running"][0][1] = "ours"
    replies["/system_stats"] = {"devices": [gpu]}
    meter.sample("", {}, "ours")
    assert not meter.gpu
    for gpu["vram_free"] in [40, 110]:
        meter.sample("", {}, "ours")
    assert meter.gpu == dict(device="card", total_bytes=120, peak_bytes=80, samples=2)


def test_events_and_bad_telemetry():
    start = ["execution_start", {"timestamp": 9000}]
    end = ["execution_error", {"timestamp": 11111}]
    assert monitor.execution_ms({"messages": [None, 1, start, end]}) == 2111
    assert monitor.execution_ms({"messages": [end, start]}) is None
    assert measurements("bad")["gpu"] is None
    assert measurements({"provider": {"comfy_metrics": {"execution_ms": True}}})["execution_ms"] is None


def _record(scene, *, ms=168021, hourly=1580000, **other):
    data = dict(generation=dict(workflow="Wan 2.2 · 首尾帧", hourly_micros=hourly, currency="CNY"),
                provider=dict(comfy_metrics=dict(execution_ms=ms, transfer_ms=150,
                                                 gpu=dict(total_bytes=100, peak_bytes=70, samples=3))))
    return _job(scene, provider_code="comfyui", resources_json=json.dumps(data),
                elapsed_ms=204604, provider_request_id="same-prompt", **other)


def test_measured_proration_and_duplicate(scene, request):  # noqa: F811
    client, _, _, sid, url = scene
    instance = engine_instances.create(dict(engine_code="comfyui", display_name="涨价后",
                                            endpoint="http://127.0.0.1:18911",
                                            hourly_price_micros=9990000, currency="CNY"))
    request.addfinalizer(lambda: engine_instances.delete(instance["id"]))
    jid = _record(scene, engine_instance_id=instance["id"])
    _record(scene, ms=None)
    bill = client.get(url).json()
    assert bill["duplicates"] == 1
    assert bill["summary"]["currencies"][0]["micros"]["snapshot"] == 73743
    total = bill["shot_totals"][0]
    assert total["shot_id"] == sid and total["count"] == 1 and total["peak_bytes"] == 70
    assert total["execution_us"] == 168021000 and total["costs"] == {"CNY": 73743}
    rows = client.get(f"/api/shots/{sid}/workbench").json()["videos"]["jobs"]
    meter = next(j["meter"] for j in rows if j["job_id"] == jid)
    assert meter["gpu"]["peak_bytes"] == 70 and meter["execution_us"] == 168021000
    assert meter["transfer_us"] == 150000 and meter["cost_micros"] == 73743
    assert client.get(f"/api/jobs/{jid}").json()["rental_cost_micros"] == 73743
    assert client.get(url + "?hourly_rate=2").json()["rows"][-1]["basis"] == "manual"


@pytest.mark.parametrize("ms,rate", [(None, 1580000), (5000, None)])
def test_incomplete_meter_not_priced_from_wall(scene, ms, rate):  # noqa: F811
    c, _, _, _, url = scene
    _record(scene, ms=ms, hourly=rate)
    row = c.get(url).json()["rows"][0]
    assert row["basis"] == "missing" and row["cost_micros"] is None


def test_reconciliation_overrides_snapshot_even_for_zero(scene):  # noqa: F811
    c, _, _, _, url = scene
    _record(scene, actual_cost_micros=0, currency="USD")
    _record(scene)
    bill = c.get(url).json()
    assert bill["summary"]["currencies"][0]["micros"]["actual"] == 0
    assert bill["duplicates"] == 1
