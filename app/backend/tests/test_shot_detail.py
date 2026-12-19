"""固定机位、面部与局部特征、原声对照、选框传递和返工证据。"""
import random

import pytest
from pydantic import ValidationError

import config
import continuity_vision
import shot_detail as detail
import shot_sync
from db import in_transaction
from schemas.segment_rework import ContinuityTarget
from shot_generation import recommend
from test_segment_rework import _execute, _replace, media as media, scene as scene
from test_shot_media import has_media

BOX = dict(kind="prop", x=.30, y=.42, width=.16, height=.14, at_ms=125)


def test_motion_prompt_keeps_original_and_honors_route():
    shot = dict(summary="固定机位，行走、停步、望向海面", negative_prompt="text", first_frame_image="start")
    normal = recommend(shot)
    assert normal["motion"]["negative"] == "" and normal["prompt"] == shot["summary"]
    assert any("不读取" in n for n in normal["notes"]) and "eyes" in normal["motion"]["positive"]
    anchored = recommend(dict(shot, last_frame_image="end"))
    assert "floating feet" in anchored["motion"]["negative"] and anchored["params"]["negative_prompt"] == "text"
    chained = recommend(dict(shot, prompt="取下潮汐盘"))
    assert any("拆镜" in n for n in chained["notes"]) and "wrist" in chained["motion"]["positive"]
    assert not recommend(dict(summary="雨夜对白"))["motion"]


@pytest.mark.parametrize("regions", [[dict(BOX, x=.9)], [dict(BOX, height=0)], [dict(BOX, at_ms=True)],
                                     [BOX, BOX], [dict(BOX, kind="file")], [dict(BOX, height=float("nan"))]])
def test_region_bounds(regions):
    with pytest.raises(ValidationError):
        ContinuityTarget(job_id=1, expected_artifact_version="a"*16, expected_revision=1, artifact_index=0, regions=regions)


def test_opportunistic_check_without_cv(monkeypatch, tmp_path):
    def unavailable(_):
        raise ImportError()
    monkeypatch.setattr(detail.importlib, "import_module", unavailable)
    assert "不可用" in detail.analyze(None, {}, 0, 1, [], [BOX])["note"]
    monkeypatch.setattr(config, "SHOT_DETAIL_DIR", tmp_path)
    assert detail._networks(None) is None
    for name in detail.MODELS:
        (tmp_path/name).write_bytes(b"incomplete")
    assert detail._networks(None) is None


def test_time_boundaries_and_unknown():
    samples = [dict(ms=i*125, suspect=i in {1, 3, 4, 7, 8}) for i in range(9)]
    assert detail._events(samples, 1100) == [dict(start_ms=375, end_ms=625)]
    assert detail._identity(None, [], [], 0, 100, None, None)["state"] == "unclear"


@pytest.mark.parametrize("frames", [-7, 0, 7])
def test_speech_lag_24(frames):
    rng = random.Random(24)
    lips = [rng.random() for _ in range(85)]
    energy = [lips[(i-frames) % len(lips)]*40 for i in range(len(lips))]
    assert shot_sync.rhythm(lips, energy, hz=24)["lag_ms"] == round(frames*1000/24)
    assert "lag_ms" not in shot_sync.rhythm(lips, [8]*85, hz=24)


def test_local_change_and_locked_camera():
    cv = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    mat = np.random.default_rng(19).integers(0, 255, (180, 320, 3), dtype=np.uint8)
    frames = [mat.copy() for _ in range(10)]
    for f in frames[3:6]:
        f[40:120, 75:175] = 0
    gray = [cv.cvtColor(f, cv.COLOR_BGR2GRAY) for f in frames]
    hit = detail._track(cv, np, frames, gray, BOX, 0, 1250)
    assert hit["state"] == "risk" and hit["events"] == [{"start_ms": 375, "end_ms": 750}]
    assert detail._track(cv, np, frames, gray, dict(BOX, width=.01), 0, 1250)["state"] == "unclear"
    assert detail._camera(cv, np, gray, 0, 1250)["state"] == "clear"
    pan = [np.roll(gray[0], 3*i, axis=1) for i in range(10)]
    assert detail._camera(cv, np, pan, 0, 1250)["state"] == "risk"


@has_media
def test_keep_reset_and_replay_regions(scene, monkeypatch):
    def scan(path, info, start, end, masters, boxes, fixed):
        assert not in_transaction() and boxes == [BOX]
        return dict(checks={"prop": dict(state="risk", evidence="纹理", events=[dict(start_ms=375, end_ms=625)])})
    def failed(*_):
        raise TimeoutError()
    monkeypatch.setattr(continuity_vision, "compare", failed)
    monkeypatch.setattr(detail, "analyze", scan)
    monkeypatch.setattr(shot_sync, "check", lambda *_: dict(state="risk", evidence="音轨"))
    url, target = scene.url+"/continuity", scene.target
    def post(**kw):
        return scene.c.post(url, json={**target, **kw})
    assert post(regions=[dict(BOX, at_ms=1120)]).status_code == 422
    report = post(regions=[BOX], dialogue=False).json()
    assert report["ranges"][0]["checks"] == ["detail_prop"]
    assert post().json()["detail"]["regions"] == [BOX]
    cleared = post(regions=[], dialogue=True).json()
    assert cleared["detail"]["regions"] == [] and not cleared["ranges"] and "音轨" in cleared["reason"]
    assert post(dialogue=None).json()["detail"]["dialogue"] is False


@has_media
def test_replaced_anchor_cannot_prove_recovery(scene, monkeypatch):
    monkeypatch.setattr(config, "SHOT_QC_MODEL", "off")
    monkeypatch.setattr("continuity_scan.scan", lambda *_: [])
    monkeypatch.setattr(detail, "analyze", lambda *_: dict(checks={
        "prop": dict(state="risk", evidence="异常", events=[dict(start_ms=250, end_ms=500)])}))
    anchor = dict(BOX, at_ms=250)
    first = scene.c.post(scene.url+"/continuity", json=scene.target | {"regions": [anchor]}).json()
    assert first["detail"]["regions"] == [anchor]
    task = _execute(scene, _replace(scene))
    jobs = scene.c.get(f"/api/shots/{scene.sid}/workbench").json()["videos"]["jobs"]
    report, = next(j for j in jobs if j["job_id"] == task["job_id"])["continuity"]
    assert report["recheck"]["outcome"] == "unclear"
    assert not report["detail"]["regions"] and "重新框选" in report["detail"]["note"]
