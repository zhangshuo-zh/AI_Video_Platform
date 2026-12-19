"""镜头动作选择与项目私有选段。媒体测试只使用隔离库和 FFmpeg 测试卡。"""
from pathlib import Path

import pytest
from fastapi import HTTPException

import motion_library as ml
from db import in_transaction
from repositories import motion_clips
from services.production_pkg import segment_media
from services.production_pkg.segment_source import Selection
from shot_generation import recommend
from test_segment_rework import media as media, scene as scene
from test_shot_media import has_media
from test_shots import _episode, _shot


@pytest.mark.parametrize("summary,tail,kind,code,workflow", [
    ("固定机位，向前行走后停稳", "", "gait", "stop", "ltx-av"),
    ("固定机位，向前行走后停稳", "last.png", "anchors", "stop", "wan-i2v"),
    ("女侠察觉异动，望向海面", "", "reaction", "look", "ltx-av"),
    ("她抬眸，望向海面", "", "reaction", "react", "ltx-av"),
    ("他右手解扣，取下玉佩", "", "contact", "take", "wan-i2v"),
    ("盘面指针转动", "last.png", "contact", "dial", "wan-i2v"),
    ("雨夜两人交锋", "", "action", "fight", "wan-i2v"),
    ("回廊，女子反问", "", "dialogue", "speech", "ltx-av"),
])
def test_motion_and_route(summary, tail, kind, code, workflow):
    p = recommend(dict(summary=summary, last_frame_image=tail, first_frame_image="start.png", negative_prompt="blur"))
    d = p["direction"]
    assert p["ready"] and p["kind"] == kind and d["default"] == code
    assert p["workflow"] == workflow and p["prompt"] == summary
    assert d["negative_active"] == (workflow == "wan-i2v")
    assert all(bool(c["negative"]) == d["negative_active"] for c in d["library"])
    assert d["steps"][0]["code"] == code


def test_explicit_camera_beats_inference_and_keep_negatives():
    p = recommend(dict(summary="固定机位，停步", camera_move="向前跟拍", negative_prompt="Blur，HIGH kick, blur",
                       last_frame_image="end"))
    assert p["direction"]["camera"] == "free"
    assert "tripod" not in p["motion"]["positive"]
    words = p["motion"]["negative"].lower().split(", ")
    assert words.count("blur") == words.count("high kick") == 1 and "tracking shot" not in words
    assert not ml.detect("不要转头，不要行走")
    assert not ml.detect("避免拔剑，禁止迈步，不解扣，勿取下")
    assert ml.detect("取下潮汐盘，指针转动，抬眼") == ["take", "dial", "react"]
    sword = recommend(dict(summary="她拔剑出鞘，稳住剑身"))
    assert sword["workflow"] == "wan-i2v" and sword["motion"]["code"] == "draw"
    assert "clasp" not in sword["motion"]["positive"]
    assert not recommend({"summary": "空镜，海浪拍打礁石"})["direction"]["default"]


def test_suggest_split_and_only_one_primary():
    p = recommend(dict(summary="走近停步，转头望向海面，解下潮汐盘，指针转动"))
    assert p["direction"]["codes"] == ["stop", "look", "take", "dial"]
    assert p["direction"]["split"] and p["motion"]["code"] == "take"
    assert "needle" not in p["motion"]["positive"]
    assert "Short low steps" not in p["motion"]["positive"]


def record(s, **opts):
    return s.c.post(s.url+"/motions", json={**s.body, "label": "前脚落地", "code": "stop", **opts})


@has_media
def test_motion_scoping_preview_and_removal(scene, fresh_project):
    s = scene
    url = s.url+"/motions"
    original = s.src.read_bytes()
    cid = record(s, purpose="timing").json()["id"]
    assert record(s, purpose="timing").json()["id"] == cid
    assert len(s.c.get(url).json()["items"]) == 1
    assert not s.c.get(url+"?code=take").json()["items"]
    another = _shot(s.c, s.eid)["id"]
    local = f"/api/shots/{another}/segment-rework/motions"
    assert s.c.get(local).json()["items"][0]["start_frame"] == s.body["start_frame"]
    resp = s.c.get(f"{local}/{cid}/source", headers={"Range": "bytes=0-31"})
    assert resp.status_code == 206 and resp.content == original[:32]
    _, eid = _episode(fresh_project)
    other = f"/api/shots/{_shot(s.c, eid)['id']}/segment-rework/motions"
    assert not s.c.get(other).json()["items"]
    assert s.c.get(f"{other}/{cid}/source").status_code == 404
    assert s.c.delete(f"{other}/{cid}").status_code == 404
    assert s.c.delete(f"{local}/{cid}").status_code == 200
    assert s.c.get(f"{local}/{cid}/source").status_code == 404
    assert s.c.get(f"/api/jobs/{s.jid}/artifacts/0").content == original


@has_media
def test_invalid_or_changed_reference(scene):
    s = scene
    for change in [dict(code="not-a-cue"), dict(end_frame=17), dict(end_frame=4), dict(label=" "),
                   dict(purpose="publish"), dict(path="/tmp/other"), dict(start_frame=True)]:
        assert record(s, **change).status_code == 422
    assert record(s, source_sha256="a"*64).status_code == 409
    assert record(s, expected_revision=44).status_code == 409
    assert record(s, expected_artifact_version="e"*16).status_code == 409
    cid = record(s).json()["id"]
    from repositories.jobs import jobs
    import jobfiles
    path = jobfiles.artifact_at(jobs.get(s.jid)["result_paths_json"], 0)
    assert isinstance(path, Path)
    path.write_bytes(s.patch)
    assert s.c.get(f"{s.url}/motions/{cid}/source").status_code == 409


@has_media
def test_motion_write_rechecks_and_avoids_lock(scene, monkeypatch):
    s = scene
    inspect = segment_media.inspect
    def slow(path):
        assert not in_transaction()
        return inspect(path)
    def fail(*_):
        assert in_transaction()
        raise HTTPException(409, "来源变更")
    monkeypatch.setattr(segment_media, "inspect", slow)
    monkeypatch.setattr(Selection, "recheck", fail)
    assert record(s).status_code == 409
    assert not motion_clips.page(s.pid, 100, "")


def test_switch_respects_anchors_and_rebuilds_parameter_set():
    shot = dict(summary="走近，减速停步", duration=2, negative_prompt="blur", first_frame_image="start.png")
    base, alt = recommend(shot), recommend(shot, alternate=True)
    assert base["switchable"] and base["params"]["frames"] == 49 and "negative_prompt" not in base["params"]
    assert alt["params"]["frames"] == 33 and alt["workflow"] == "wan-i2v"
    assert "blur" in alt["motion"]["negative"] and alt["params"]["output_node"] == "18"
    for constraints in [dict(last_frame_image="end.png"), dict(aspect="9:16")]:
        locked = recommend(shot | constraints, alternate=True)
        assert not locked["switchable"] and locked["workflow"] == "wan-i2v"


def test_hand_at_rest_does_not_silence_speech():
    scene = dict(summary="人物反问时手指微动", first_frame_image="first")
    audio = [dict(kind="dialogue", text="你敢？")]
    plan = recommend(scene, audio)
    assert plan["workflow"] == "ltx-av" and "你敢？" in plan["prompt"]
    assert plan["direction"]["default"] == "speech"
    assert recommend(dict(scene, summary="她说话同时解扣取下铜镜"), audio)["workflow"] == "wan-i2v"
