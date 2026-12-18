"""逐镜选片和冻结的约束，可在无 Worker 的环境单独运行。"""
from __future__ import annotations

import hashlib

import pytest

from composition import sources, validators


def test_pinned_video_belongs_to_exact_project_episode_shot():
    shot = dict(id=3, seq=1)
    job = dict(id=4, project_id=1, episode_id=2, shot_id=3, capability="video", status="succeeded")
    assert sources.pinned_video(1, 2, shot, job) is job
    for field, value in (("project_id", 8), ("episode_id", 8), ("shot_id", 8),
                         ("capability", "image"), ("status", "failed")):
        with pytest.raises(ValueError, match="第 1 镜钉的作业 #4"):
            sources.pinned_video(1, 2, shot, {**job, field: value})


def test_only_automatic_animatic_can_fall_back_to_still(tmp_path, monkeypatch):
    target = tmp_path / "frame.png"
    target.write_bytes(b"fixture")
    monkeypatch.setattr(sources, "FILES_DIR", tmp_path)
    monkeypatch.setattr(validators, "inspect", lambda _: dict(has_video=True, bytes=7, width=100, height=100))
    shot = dict(id=3, seq=2, revision=4, summary="入场", duration=2.5, trim_in_ms=200, trim_out_ms=0,
                first_frame_image=target.name, asset_ids="[8]", transition="cut")
    assets = {8: dict(kind="prop", name="罗盘")}
    args = dict(require_approved=True, stale=set(), states={}, image=None, assets=assets, variants={})
    for selection in ("pipeline", "history", "adopted"):
        with pytest.raises(ValueError, match="第 2 镜"):
            sources.freeze_shot(shot, None, selection=selection, animatic=True, **args)
    with pytest.raises(ValueError, match="没有成功的视频作业"):
        sources.freeze_shot(shot, None, selection="auto", animatic=False, **args)
    frozen = sources.freeze_shot(shot, None, selection="auto", animatic=True, **args)
    assets[8]["name"] = "新名称"
    shot["trim_in_ms"] = 0
    assert frozen["continuity_assets"][0]["name"] == "罗盘"
    assert (frozen["raw_duration_ms"], frozen["trim_in_ms"], frozen["duration_ms"]) == (2500, 200, 2300)
    assert frozen["video"]["sha256"] == hashlib.sha256(b"fixture").hexdigest()
    assert frozen["video"]["source_root"] == "files" and frozen["video"]["job_id"] is None


def test_invalid_frozen_rows_fail_before_loading_sources():
    for rows in ({"shot_id": 1}, [None]):
        with pytest.raises(validators.MediaInvalid, match="冻结镜头列表"):
            validators.verify_inputs(dict(schema=validators.TIMELINE_SCHEMA, project_id=1, episode={"id": 2},
                                          shots=rows), probe=False)
