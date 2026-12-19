"""单镜质检只提供建议，不能签字、改计量或导致已取回视频被重跑。"""
import json
import random
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import config
import jobfiles
import shot_flicker
import shot_quality as qc
import shot_sync
import shot_vision
import worker
from repositories.jobs import jobs
from services.asset_vision_transport import _VisionError
from test_production_cost import _job, scene as scene


@pytest.mark.parametrize("code,repeated,expected", [
    ("hands", False, "repair"), ("duplicate", False, "repair"),
    ("identity", False, "rerun"), ("av_sync", False, "repair"),
    ("flicker", False, "repair"), ("flicker", True, "rerun"), ("", False, "review"),
])
def test_advice(code, repeated, expected):
    checks = {c: dict(state="risk" if c == code else "clear", recurrent=repeated) for c in qc.CODES}
    kind, note = qc.advise(checks)
    assert kind == expected
    if code == "av_sync":
        assert "保留原画面" in note


def test_flash_cut_and_local_glow():
    base = bytes([80])*shot_flicker.PIXELS
    bright = bytes([195])*len(base)
    glow = bright[:120]+base[120:]
    assert not shot_flicker.flashes([base, glow, base, bright, bright], [0, 50, 100, 150, 200])
    assert not shot_flicker.flashes([base, bright, base], [0, 50, 400])
    assert shot_flicker.flashes([base, bright, base], [0, 50, 100]) == [(0, 100)]


@pytest.mark.parametrize("offset,tail,state", [(120, 0, "risk"), (-121, 0, "risk"),
                                               (0, -250, "risk"), (0, -18, "unclear")])
def test_timing(offset, tail, state, monkeypatch):
    monkeypatch.setattr(shot_sync, "lip_probe", lambda *_: {})
    info = dict(has_audio=True, video_start_time_ms=17, audio_start_time_ms=17+offset,
                video_duration_ms=3708, audio_duration_ms=3708+tail)
    result = shot_sync.check(info, None, "", True)
    assert result["state"] == state and result["end_delta_ms"] == offset+tail
    assert shot_sync.check(dict(has_audio=False), None, "", True)["state"] == "risk"
    assert shot_sync.check(dict(has_audio=False), None, "", False)["state"] == "na"


def test_content_lag_with_equal_timestamps(monkeypatch):
    rng = random.Random(91)
    lips = [rng.random() for _ in range(72)]
    levels = [0]*4+[x*50 for x in lips[:-4]]
    match = shot_sync.rhythm(lips, levels)
    assert match["lag_ms"] == 333
    assert "lag_ms" not in shot_sync.rhythm([-1]*72, levels)
    assert "lag_ms" not in shot_sync.rhythm(lips, [8]*72)
    monkeypatch.setattr(shot_sync, "lip_probe", lambda *_: match)
    info = dict(has_audio=True, video_start_time_ms=0, audio_start_time_ms=0,
                video_duration_ms=6000, audio_duration_ms=6000)
    assert shot_sync.check(info, None, "", True)["state"] == "risk"


def test_unseen_or_untrusted_evidence():
    items = {k: dict(evidence=v, state="clear", frame=1) for k, v in
             zip(shot_vision.CHECKS, ["全程背影", "手部未入镜", "图9仅有发饰"], strict=True)}
    assert all(v["state"] == "unclear" for v in shot_vision.decode(json.dumps(items)).values())
    items["hands"].update(evidence="图2有六根分开的手指", state="risk", frame=2)
    items["duplicate"].update(evidence="图3左右各一件，共两件", state="risk", frame=3)
    parsed = shot_vision.decode(json.dumps(items))
    assert parsed["hands"]["state"] == parsed["duplicate"]["state"] == "risk"
    items["duplicate"].update(evidence="图4头饰有花朵，图5相同装饰出现两次，但为同一物品。")
    assert shot_vision.decode(json.dumps(items))["duplicate"]["state"] == "unclear"
    items["identity"]["frame"] = True
    with pytest.raises(_VisionError):
        shot_vision.decode(json.dumps(items))


def test_ambiguous_or_disabled_model_fails_closed(monkeypatch):
    monkeypatch.setattr(shot_vision.vision_ollama, "local_vision_models",
                        lambda: {k: (k, "same") for k in ("one", "two")})
    assert shot_vision.inspect(None, 3000, "same") is None
    assert shot_vision.inspect(None, 3000, "off") is None


def test_real_flash_and_vision_failure(tmp_path, monkeypatch):
    if not shutil.which(config.FFMPEG_BIN) or not shutil.which(config.FFPROBE_BIN):
        pytest.skip("需要 FFmpeg")
    path = tmp_path / "flash.mp4"
    subprocess.run([config.FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "color=s=96x64:r=20:d=1",
                    "-vf", "drawbox=color=white:t=fill:enable='eq(n,10)'", "-c:v", "mpeg4", str(path)], check=True)
    def fail(*_):
        raise TimeoutError()
    monkeypatch.setattr(shot_vision, "inspect", fail)
    r = qc.inspect(path)
    assert r["recommendation"] == "repair"
    assert r["checks"]["identity"]["state"] == "unclear"
    assert r["checks"]["flicker"]["windows_ms"] == [(450, 550)]
    assert r["checks"]["av_sync"]["state"] == "na"


@pytest.mark.parametrize("broken", [True, False])
def test_replay_worker_binding_and_advisory_only(scene, monkeypatch, broken):
    client, pid, _, sid, _ = scene
    jid = _job(scene, status="queued", provider_code="comfyui", model_code="comfyui-video")
    job = jobs.claim_next("qc-worker", 90)
    assert job["id"] == jid
    outputs = jobfiles.ensure_dirs(jid)[1]
    files = [outputs / name for name in ("receipt.json", "a.mp4", "b.mp4")]
    for i, p in enumerate(files):
        p.write_bytes(bytes([65+i])*10)
    monkeypatch.setattr(worker, "_validate", lambda *_: ({}, SimpleNamespace(meta={})))
    monkeypatch.setattr(worker, "_run_spec", lambda *_: ([jobfiles.relative(p) for p in files], 7902, "one"))
    if broken:
        def fail(*_):
            raise RuntimeError("质检服务故障")
        monkeypatch.setattr(qc, "collect", fail)
    else:
        monkeypatch.setattr(qc, "inspect", lambda path, _: dict(checks={k: dict(state="unclear") for k in qc.CODES},
                            recommendation="repair" if path.name == "a.mp4" else "review", elapsed_ms=509))
    worker.process(job, "qc-worker")
    row = jobs.get(jid)
    assert row["status"] == "succeeded" and row["elapsed_ms"] == 7902
    assert json.loads(row["resources_json"])["wall_ms"] == 7902
    def current():
        return client.get(f"/api/shots/{sid}/workbench").json()["videos"]["jobs"][0]
    data = current()
    assert not data["sign"] and not data["whole_approved"] and len(jobs.ids_for_project(pid)) == 1
    if broken:
        assert not data["quality"]
    else:
        assert [(r["index"], r["recommendation"]) for r in data["quality"]] == [(1, "repair"), (2, "review")]
        files[1].write_bytes(b"Z"*10)
        assert current()["quality"] is None
