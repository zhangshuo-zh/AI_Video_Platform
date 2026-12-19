"""生成后镜间核对、上下文失效和原帧区间复检。"""
import json
from types import SimpleNamespace

import pytest
from PIL import Image

import config
import continuity_context as context
import continuity_scan as scan
import continuity_vision as vision
import jobfiles
import shot_continuity as qc
import worker
from db import get_conn, in_transaction
from repositories.content import assets, shots, variants
from repositories.jobs import jobs
from services.asset_vision_transport import _VisionError
from test_segment_rework import _replace, _execute, media as media, scene as scene
from test_shot_media import _upload, has_media
from test_shots import _asset, _episode, _shot


def test_rapid_insert_has_exact_anchors_without_cut_or_flash():
    normal = bytes([20])*scan.SIZE
    wrong = bytes([176])*scan.SIZE
    assert scan.windows(normal*10+wrong*10, 16) == []
    assert scan.windows(normal*8+wrong+normal*8, 16) == []
    r, = scan.windows(normal*8+wrong*15+normal*9, 16)
    assert (r["start_frame"], r["end_frame"], r["first_changed"], r["last_changed"]) == (7, 24, 8, 22)


def test_same_name_different_identity_and_declared_prop_change():
    char = dict(id=8, name="岑听澜", kind="character", variants=[])
    prop = dict(id=9, name="盘", kind="prop", variants=[dict(id=1, name="悬挂")])
    held = {**prop, "variants": [dict(id=2, name="托起")]}
    shared, changes = context.shared([char, held], [dict(char, id=10), prop])
    assert not shared and changes == [dict(name="盘", before=["悬挂"], current=["托起"])]
    assert context.shared([char, held], [char, held]) == ([char, held], [])


def test_constrained_evidence_and_no_false_clear():
    schema = vision._schema({"scene": ["scene", "next"], "prop": []}, 3)
    item = dict(evidence="场景未提供，无法判断", state="clear", frame=1, reference="scene")
    assert vision.decode(json.dumps(dict(scene=item)), schema)["scene"]["state"] == "unclear"
    for change in (dict(reference="character"), dict(frame=4), dict(frame=True), dict(extra=4)):
        with pytest.raises(_VisionError):
            vision.decode(json.dumps(dict(scene=item | change)), schema)


@pytest.mark.parametrize("risks,kind,expected", [
    (["identity"], "visual", "rerun"), (["identity", "outfit"], "insert", "repair"),
    (["scene"], "visual", "repair"), (["prop"], "visual", "repair"), ([], "", "review")])
def test_advisory(risks, kind, expected):
    checks = {c: {"state": "risk" if c in risks else "unclear"} for c in vision.NAMES}
    assert qc._verdict(checks, [{"kind": kind}] if kind else [], False)[0] == expected


@has_media
def test_recheck_and_stale_selection(scene, monkeypatch):
    s = scene
    url = s.url+"/continuity"
    original = jobs.get(s.jid)
    assert s.c.post(url, json=s.target | {"expected_revision": 42}).status_code == 409
    assert s.c.post(url, json=s.target | {"expected_artifact_version": "0"*16}).status_code == 409
    assert s.c.post(url, json=s.target | {"artifact_index": 5}).status_code == 409
    assert s.c.post(url, json=s.target | {"url": "http://example.invalid"}).status_code == 422
    def interrupted(*_):
        raise TimeoutError()
    monkeypatch.setattr(vision, "compare", interrupted)
    response = s.c.post(url, json=s.target)
    assert response.status_code == 200, response.text
    assert all(item["state"] == "unclear" for item in response.json()["checks"].values())
    assert not jobs.save_continuity(original, 0, {"bad": True})
    assert len(jobs.ids_for_project(s.pid)) == 1
    assert jobs.get(s.jid)["elapsed_ms"] == original["elapsed_ms"]


@has_media
def test_splice_rechecks_same_frames_without_write_lock(scene, monkeypatch):
    s = scene
    calls = []
    def fake(ctx, path, times):
        assert not in_transaction()
        calls.append(times)
        items = {c: dict(state="clear", evidence="测试回执一致", reference="prev", frame=2) for c in vision.NAMES}
        if len(calls) == 1:
            items["outfit"]["state"] = "risk"
        return dict(checks=items, sides_ms={}, times_ms=times, model_key="test")
    monkeypatch.setattr(vision, "compare", fake)
    monkeypatch.setattr(config, "SHOT_QC_MODEL", "off")
    monkeypatch.setattr(scan, "scan", lambda *_: [])
    s.body.update(start_frame=6, end_frame=10)
    first = s.c.post(s.url+"/continuity", json=s.target).json()
    assert first["recommendation"] == "repair"
    task = _execute(s, _replace(s))
    rows = s.c.get(f"/api/shots/{s.sid}/workbench").json()["videos"]["jobs"]
    assert calls[0] == calls[1] and len(calls) == 2
    repaired, = next(r for r in rows if r["job_id"] == task["job_id"])["continuity"]
    assert repaired["recheck"]["outcome"] == "not_reproduced"
    assert repaired["recheck"]["source_job_id"] == s.jid
    assert repaired["sha256"] != first["sha256"] and all(not j["sign"] for j in rows)
    assert next(r for r in rows if r["job_id"] == task["job_id"])["quality"][0]["checks"]["av_sync"]


@has_media
def test_context_changed_during_inference_discards_report(scene, monkeypatch):
    s = scene
    def change(*_):
        shots.create(s.eid, "新增后镜", "", 1, [])
        raise TimeoutError()
    monkeypatch.setattr(vision, "compare", change)
    response = s.c.post(s.url+"/continuity", json=s.target)
    assert response.status_code == 409
    assert not qc._saved(jobs.get(s.jid))


@has_media
def test_asset_variant_and_neighbor_change(fresh_project, as_role, media, monkeypatch):
    monkeypatch.setattr(config, "SHOT_QC_MODEL", "off")
    c = as_role("editor")
    pid, eid = _episode(fresh_project)
    who = _asset(c, pid, "角色甲")
    prop = _asset(c, pid, "道具乙", "prop")
    form = variants.create(asset_id=prop, variant_type="prop_form", name="拿在手里")["id"]
    prev = _shot(c, eid, asset_ids=[who, prop])["id"]
    sid = _shot(c, eid, asset_ids=[who, prop], variant_ids=[form])["id"]
    for aid in (who, prop):
        rel = f"{aid}/master.png"
        p = config.FILES_DIR/rel
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (90, 90), "blue").save(p)
        assets.add_image(aid, rel)
    def upload(shot_id, key):
        return _upload(c, shot_id, media[0].read_bytes(), key=key).json()["job_id"]
    jid = upload(sid, "current")
    def view():
        return c.get(f"/api/shots/{sid}/workbench").json()["videos"]["jobs"][0]
    target = dict(job_id=jid, expected_artifact_version=view()["artifact_version"], artifact_index=0, expected_revision=1)
    url = f"/api/shots/{sid}/segment-rework/continuity"
    r = c.post(url, json=target).json()
    assert r["plan"]["neighbors"]["prev"]["skip"]
    assert set(r["plan"]["images"]) == {"character"}
    left = upload(prev, "left")
    assert view()["continuity"] == [dict(index=0, stale=True)]
    r = c.post(url, json=target).json()
    assert r["plan"]["neighbors"]["prev"]["job_id"] == left
    assert r["plan"]["neighbors"]["prev"]["checks"] == ["identity", "outfit"]
    Image.new("RGB", (90, 90), "red").save(config.FILES_DIR/f"{who}/master.png")
    assert view()["continuity"][0]["stale"]
    assert c.post(url, json=target | dict(job_id=left)).status_code == 404


@has_media
def test_generated_video_triggers_check(scene, monkeypatch):
    s = scene
    monkeypatch.setattr(config, "SHOT_QC_MODEL", "off")
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='queued',provider_code='comfyui',model_code='comfyui-video' WHERE id=?", (s.jid,))
    paths = json.loads(jobs.get(s.jid)["result_paths_json"])
    assert jobfiles.resolve_artifact(paths[0])
    monkeypatch.setattr(worker, "_validate", lambda *_: ({}, SimpleNamespace(meta={})))
    monkeypatch.setattr(worker, "_run_spec", lambda *_: (paths, 1234, "simulated"))
    assert worker.run_once("qc-verify") == s.jid
    row = jobs.get(s.jid)
    assert row["status"] == "succeeded" and row["elapsed_ms"] == 1234
    assert qc._saved(row)["0"]["complete_scan"]


def test_labeled_comparison_covers_all_references():
    import base64
    import io
    def jpeg(color):
        buf = io.BytesIO()
        Image.new("RGB", (60, 60), color).save(buf, "JPEG")
        return base64.b64encode(buf.getvalue()).decode("ascii")
    refs = {k: jpeg("blue") for k in vision.LABELS}
    panel = vision._panel([jpeg("red")]*3, refs)
    with Image.open(io.BytesIO(base64.b64decode(panel))) as result:
        for r in range(3):
            for c in range(3):
                pixel = result.getpixel((c*384+192, r*288+159))
                assert pixel[2 if r else 0] > 240 and pixel[0 if r else 2] < 10


def test_cut_conflicts_with_clear_and_respects_trim(monkeypatch):
    ctx = context.Context(dict(trim=[0, None], limits=[]))
    monkeypatch.setattr(vision, "probe", lambda _: dict(fps=20, frames=50, duration_ms=2500, has_video=True))
    monkeypatch.setattr(scan, "scan", lambda *_: [scan.interval(10, 23, 20) | dict(kind="insert")])
    def optimistic(ctx, path, times):
        checks = {c: dict(state="clear", frame=1, evidence="声称一致") for c in vision.NAMES}
        return dict(checks=checks, times_ms=times, sides_ms={})
    monkeypatch.setattr(vision, "compare", optimistic)
    result = qc.inspect({}, None, ctx)
    assert result["recommendation"] == "repair"
    assert all(i["state"] == "unclear" for i in result["checks"].values())
    ctx.plan["trim"] = [650, 2450]
    assert qc.inspect({}, None, ctx)["ranges"] == []


def test_illumination_requires_agreeing_master_and_same_scene_neighbor(monkeypatch):
    monkeypatch.setattr(vision, "_edge_light", int)
    refs = {"scene": 170, "next": 135, "prev": 50}
    assert vision.lighting([20]*3, refs, ["scene"]) is None
    assert vision.lighting([20]*3, refs, list(refs))["conflict"] is False
    assert not vision.lighting([24, 30, 130], refs, ["scene", "next"])["conflict"]
    assert vision.lighting([24, 30, 50], refs, ["scene", "next"])["conflict"]
    assert not vision.lighting([215, 230, 235], refs, ["scene", "next"])["conflict"]
    assert vision.lighting([215, 255, 255], refs, ["scene", "next"])["conflict"]
    assert qc._verdict({}, [{"kind": "lighting"}], False)[0] == "rerun"
