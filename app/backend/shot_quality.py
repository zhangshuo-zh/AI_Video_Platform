"""生成视频的单镜检查。只推荐处理方式，不替用户签字、扣费或提交重跑。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import time

import config
import jobfiles
import shot_flicker
import shot_sync
import shot_vision
from composition import validators
from composition.service import CompositionConflict, CompositionInvalid
from log import get_logger
from services.asset_vision_transport import _VisionError
from services.artifact_state import media_index

logger = get_logger("fastvideo.shot_quality")
CODES = (*shot_vision.CHECKS, "flicker", "av_sync")


def advise(checks):
    risks = {code for code, item in checks.items() if item["state"] == "risk"}
    if "identity" in risks:
        return "rerun", "疑似身份漂移，先对照角色母版，确认后整镜重跑"
    if "flicker" in risks and checks["flicker"].get("recurrent"):
        return "rerun", "多处亮暗急变，先排除有意光效，再考虑整镜重跑"
    if risks == {"av_sync"}:
        return "repair", "先校正音轨或重新封装，保留原画面"
    if risks:
        note = "，另需检查音轨" if "av_sync" in risks else ""
        return "repair", "回放疑点，确认后只修异常片段" + note
    if any(item["state"] == "unclear" for item in checks.values()):
        return "review", "部分证据不足，请重点复核待确认项"
    return "review", "检查范围内未见明显异常，仍需人工审核"


def _unknown(note):
    return {"state": "unclear", "evidence": note}


def _measure(fn, *args):
    try:
        return fn(*args)
    except (validators.MediaInvalid, CompositionConflict, CompositionInvalid, _VisionError,
            OSError, subprocess.SubprocessError, ValueError, OverflowError, sqlite3.Error) as exc:
        logger.warning("shot_qc_unavailable module=%s error=%s", fn.__module__, type(exc).__name__)
        return None


def inspect(path, expect_audio=False):
    start = time.monotonic()
    checks = {code: _unknown("视频不可读或时长缺失，请核查原件") for code in CODES}
    report: dict = {"checks": checks}
    demuxer = "matroska" if path.suffix.lower() in (".webm", ".mkv") else "mov"
    info = _measure(lambda: validators.inspect(path, demuxer=demuxer, timings=True))
    duration = (info.get("video_duration_ms") or info.get("duration_ms")) if info and info["has_video"] else None
    if duration and duration > 0:
        report.update(duration_ms=duration)
        checks["flicker"] = _measure(shot_flicker.check, path, demuxer, info) or _unknown("逐帧解码失败")
        checks["av_sync"] = _measure(shot_sync.check, info, path, demuxer, expect_audio) or _unknown("轨道检查失败")
        result = _measure(shot_vision.inspect, path, duration, config.SHOT_QC_MODEL)
        if result:
            times = result["times_ms"]
            report.update(model=result["model"], model_key=result["model_key"], times_ms=times,
                          checked_at=result["checked_at"], vision_ms=result["elapsed_ms"])
            for code, item in result["items"].items():
                t = times[item["frame"]-1]
                checks[code] = dict(item, start_ms=max(0, t-250), end_ms=min(duration, t+350))
        else:
            for code in shot_vision.CHECKS:
                checks[code] = _unknown("未取得视觉证据，请检查本机 Ollama 模型、取帧和响应")
    kind, reason = advise(checks)
    return dict(**report, recommendation=kind, reason=reason, elapsed_ms=round(1000*(time.monotonic()-start)))


def collect(manifest, proof, expect_audio):
    reports = []
    for i, entry in enumerate(manifest):
        if media_index(manifest, "video", index=i) is None or not proof.digests[i]:
            continue
        path = jobfiles.resolve_artifact(entry["path"])
        if path:
            result = _measure(inspect, path, expect_audio)
            if result:
                reports.append(dict(index=i, sha256=proof.digests[i], **result))
    if not reports or not proof.matches(manifest):
        return None
    return {"version": proof.version, "reports": reports}


def current(job, state):
    """换片或调序后不复用旧结论。历史作业没有报告也可人工审核。"""
    if job["capability"] != "video" or job["status"] != "succeeded" or not state.version:
        return None
    try:
        resources = json.loads(job["resources_json"])
        qc = resources.get("shot_quality")
        if not qc or qc.get("version") != state.version:
            return None
        digests = resources["artifact_sha256"]
        reports = [r for r in qc["reports"] if type(r["index"]) is int
                   and media_index(state.manifest, "video", index=r["index"]) is not None
                   and r["sha256"] == digests[r["index"]] and r["sha256"]
                   and r["recommendation"] in ("review", "repair", "rerun")
                   and set(r["checks"]) == set(CODES)]
        return reports or None
    except (ValueError, IndexError, KeyError, TypeError, AttributeError, RecursionError):
        return None
