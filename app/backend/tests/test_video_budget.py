"""提交前评估与送单快照共用同一批历史。测试卡型与数值均在隔离库。"""
import json

import pytest

from config import FRONTEND_DIR
from db import get_conn
from repositories.engine_instances import engine_instances
from repositories.jobs import jobs
from test_production_cost import _job, scene as scene

GIB = 2**30
WAN = dict(width=832, height=480, frames=33, fps=16, steps=20)
LTX = dict(width=1536, height=896, frames=89, fps=24,
           workflow_json=(FRONTEND_DIR / "workflows/ltx-av.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def isolated_nodes():
    before = {n["id"] for n in engine_instances.instances()}
    yield
    for n in engine_instances.instances():
        if n["id"] not in before:
            engine_instances.delete(n["id"])


def node(port=18100, gb=32, rate=1580000, gpu="A", enabled=True):
    return engine_instances.create(dict(engine_code="comfyui", display_name=gpu, gpu_name=gpu,
        endpoint=f"http://127.0.0.1:{port}", hourly_price_micros=rate,
        currency="CNY", vram_gb=gb, enabled=int(enabled)))["id"]


def record(fixture, instance, params, *, ms=168021, peak=27, request=None, **fields):
    device = dict(peak_bytes=int(peak*GIB), total_bytes=32*GIB, samples=15) if peak else None
    workflow = "LTX-2.5 · 音画" if params.get("workflow_json") else (
        "Wan 2.2 · 首尾帧" if params.get("last_frame_image") else "Wan 2.2 · 首帧")
    resources = dict(generation=dict(gpu_name="A", hourly_micros=8880000, workflow=workflow),
                     provider=dict(comfy_metrics=dict(execution_ms=ms, gpu=device)))
    return _job(fixture, provider_code="comfyui", model_code="comfyui-video", engine_instance_id=instance,
                params_json=json.dumps(params), resources_json=json.dumps(resources),
                provider_request_id=request, elapsed_ms=777777, **fields)


def estimate(fixture, instance, params=WAN, **kwargs):
    c, pid, *_ = fixture
    r = c.post(f"/api/projects/{pid}/video-forecast", json=dict(params, instance_id=instance, **kwargs))
    assert r.status_code == 200, r.text
    return r.json()


def test_one_reference_then_measured_mean_and_snapshot(scene):
    c, pid, eid, sid, _ = scene
    i = node()
    record(scene, i, WAN, request="one")
    one = estimate(scene, i)
    assert one["ms"] is None and one["reference_ms"] == 168021 and one["reference_cost_micros"] == 73743
    assert one["risk"] == "room" and one["peak_bytes"] == 27*GIB
    record(scene, i, WAN, ms=120001, peak=31, request="two")
    r = estimate(scene, i)
    assert r["risk"] == "tight" and r["ms"] == 144011 and r["n"] == 2
    assert r["cost_micros"] == round(144011 * 1580000 / 3600000)
    job = c.post("/api/jobs", json=dict(project_id=pid, episode_id=eid, shot_id=sid, capability="video",
                 execution_mode="local", provider_code="comfyui", model_code="comfyui-video", engine_instance_id=i,
                 prompt="海岸", params=dict(WAN, image=f"shots/{pid}/a.png")))
    assert job.status_code == 202, job.text
    saved = json.loads(jobs.get(job.json()["id"])["forecast_json"])
    assert saved == {k: v for k, v in r.items() if k != "suggestions"}
    with get_conn() as conn:
        conn.execute("UPDATE engine_instance SET hourly_price_micros=2990000 WHERE id=?", (i,))
    assert estimate(scene, i)["cost_micros"] != saved["cost_micros"]
    assert json.loads(jobs.get(job.json()["id"])["forecast_json"]) == saved


def test_schedule_keeps_distinct_workflow_profiles(scene):
    from services.production_pkg.forecast import schedule

    record(scene, i := node(), WAN)
    record(scene, i, dict(WAN, steps=15))
    record(scene, i, dict(WAN, last_frame_image="a.png"))
    record(scene, i, WAN, ms=None)
    report = schedule(scene[1], 1)
    assert report["sample_jobs"] == 3 and len({g["profile"] for g in report["groups"]}) == 3
    assert report["avg_ms_per_shot"] is None


def test_not_comparable(scene):
    i = node()
    record(scene, i, WAN, request="same")
    record(scene, i, WAN, request="same")
    for params in [dict(WAN, last_frame_image="end"), dict(WAN, fps=24), dict(WAN, steps=5), dict(WAN, frames=25),
                   dict(WAN, workflow_json='{"1":{"class_type":"SaveVideo"}}')]:
        record(scene, i, params, ms=100, peak=31)
    record(scene, i, WAN, ms=50, peak=32, status="failed")
    record(scene, i, WAN, ms=65, peak=31, shot_id=None, segment_source_json="{}")
    result = estimate(scene, i)
    assert result["n"] == 1 and result["peak_bytes"] == 27*GIB
    assert estimate(scene, i, last_frame=True)["reference_ms"] == 100
    assert estimate(scene, i, segment=True)["reference_ms"] == 65
    assert estimate(scene, i, width=640)["peak_bytes"] is None


def test_workflow_graph_controls_output_and_custom_is_unknown(scene):
    i = node()
    record(scene, i, LTX, ms=102495, peak=31.1)
    r = estimate(scene, i, dict(LTX, width=640, height=384))
    assert r["width"] == 1536 and r["reference_cost_micros"] == 44984
    assert r["risk"] == "tight" and r["workflow"] == "ltx-av"
    graph = json.loads(LTX["workflow_json"])
    graph["6"]["inputs"].update(width=384, height=224)
    trial = estimate(scene, i, dict(LTX, workflow_json=json.dumps(graph)))
    assert trial["width"] == 768 and trial["ms"] is None and trial["peak_bytes"] is None
    graph["1"]["inputs"]["unet_name"] = "another.safetensors"
    custom = estimate(scene, i, dict(LTX, workflow_json=json.dumps(graph)))
    assert custom["reason"] == "unsupported" and not custom["suggestions"]


def test_smaller_node_fallback_and_locked_segment(scene):
    i = node()
    record(scene, i, LTX, ms=102495, peak=31.1)
    small = node(18101, 24, gpu="B")
    large = node(18102, 48, gpu="C")
    disabled = node(18103, 64, gpu="D", enabled=False)
    result = estimate(scene, small, LTX)
    assert result["risk"] == "over" and result["peak_source"] == "other"
    assert not result["ms"] and not result["reference_ms"] and not result["cost_micros"]
    assert [a["kind"] for a in result["suggestions"]] == ["resize", "wan", "node"]
    assert result["suggestions"][-1]["instance_id"] == large
    assert estimate(scene, disabled)["reason"] == "no_node"
    record(scene, i, dict(WAN, last_frame_image="end"), shot_id=None, segment_source_json="{}")
    segment = estimate(scene, small, segment=True, last_frame=True)
    assert {a["kind"] for a in segment["suggestions"]} == {"node"}
    assert {a["instance_id"] for a in segment["suggestions"]} == {large, i}


def test_unknowns_and_observed_capacity(scene):
    i = node(gb=None, rate=None)
    assert estimate(scene, i)["capacity_bytes"] is None
    record(scene, i, WAN, peak=0)
    r = estimate(scene, i)
    assert r["risk"] == "unknown" and r["reference_cost_micros"] is None
    record(scene, i, WAN, peak=31, ms=None)
    r = estimate(scene, i)
    assert r["n"] == 1 and r["capacity_source"] == "history" and r["risk"] == "tight"
    assert r["suggestions"][0]["kind"] == "resize"


def test_probe_ttl_and_no_cross_project_samples(scene, monkeypatch, fresh_project):
    import engines
    i = node()
    record(scene, i, WAN)
    parsed = engines._describe("comfyui", dict(devices=[dict(type="cuda", vram_total=24*GIB)]))
    assert parsed["vram_total"] == 24*GIB
    status = engines.EngineStatus("ok", "", parsed)
    monkeypatch.setattr(engines, "peek", lambda *_: (status, 1))
    assert estimate(scene, i)["risk"] == "over"
    monkeypatch.setattr(engines, "peek", lambda *_: (status, 25))
    assert estimate(scene, i)["risk"] == "room"
    other = fresh_project("editor")
    assert estimate((scene[0], other), i)["vram_n"] == 0


@pytest.mark.parametrize("bad", [dict(instance_id=-1), dict(width=True), dict(peak_bytes=1200),
                                dict(workflow_json=" " * 262145)])
def test_reject_forged_or_unbounded_inputs(scene, bad):
    c, pid, *_ = scene
    assert c.post(f"/api/projects/{pid}/video-forecast", json=bad).status_code == 422
