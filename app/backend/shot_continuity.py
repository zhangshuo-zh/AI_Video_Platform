"""单镜连贯性检查与返工复检。耗时检查不持写锁，不改签字和采用状态。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from datetime import datetime

from fastapi import HTTPException

import continuity_context
import continuity_scan
import continuity_vision as vision
import jobfiles
import shot_detail
import shot_sync
from artifact_fingerprint import fingerprint, original_matches
from composition.service import CompositionConflict, CompositionInvalid
from composition.validators import MediaInvalid
from db import transaction
from log import get_logger
from repositories.jobs import jobs
from services.artifact_state import media_index
from services.content_operations import ContentOperationError
from services.production_pkg.segment_source import Selection

logger = get_logger("fastvideo.continuity")
_FAILURES = (MediaInvalid, ContentOperationError, CompositionConflict, CompositionInvalid, OSError,
             subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError,
             AttributeError, ArithmeticError, RuntimeError, sqlite3.Error)


def attempt(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except _FAILURES as exc:
        logger.warning("continuity_unavailable step=%s error=%s", fn.__name__, type(exc).__name__)
        return None


def _saved(job):
    try:
        saved = json.loads(job["resources_json"] or "{}").get("continuity", {})
    except (ValueError, TypeError, AttributeError, RecursionError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _baseline(job, ctx, intent):
    if not intent:
        return None
    source = jobs.get(intent["source_job_id"])
    if not source or any(source[k] != job[k] for k in ("project_id", "episode_id", "shot_id")):
        return None
    old = _saved(source).get(str(intent["source_artifact_index"]))
    if (old and old["sha256"] == intent["source_sha256"] and old["version"] == intent["source_artifact_version"]
            and old["context_key"] == ctx.key):
        return old
    return None


def _verdict(checks, segments, limited):
    risks = [c for c, item in checks.items() if item["state"] == "risk"]
    if "detail_camera" in risks:
        return "rerun", "固定机位出现持续背景偏移，请核对固定景物和运镜设定，确认后重拍整镜"
    if any(r["kind"] == "lighting" for r in segments):
        return "rerun", "多个位置的环境亮度均偏离同场参照，先核实是否有意变光或换景"
    if segments and (len(segments) >= 3 or (not any(s["kind"] == "insert" for s in segments)
                                             and "identity" in risks)):
        return "rerun", "多处异常或身份冲突，建议先对照母版核实整镜"
    if segments or risks:
        return "repair", "请回看定位区间，排除正常转场后再局部返工"
    if limited or any(i["state"] == "unclear" for i in checks.values()):
        return "review", "仍有未确认项，请对照原片与参考资料复核"
    return "review", "抽查未见明显冲突，请人工审核"


def _detail(ctx, path, info, start, end, previous, window, regions, dialogue, sync):
    old = (previous or {}).get("detail") or {}
    boxes = old.get("regions", []) if regions is None else regions
    enabled = old.get("dialogue", ctx.plan.get("dialogue", False)) if dialogue is None else dialogue
    bound = min(end, start+12000)
    if any(not start <= b["at_ms"] < bound for b in boxes):
        raise HTTPException(422, "请在本镜剪入后的前 12 秒内选择有效画面")
    dropped = []
    if window and regions is None:
        dropped = [b for b in boxes if window["start_ms"]-125 <= b["at_ms"] < window["end_ms"]+125]
        boxes = [b for b in boxes if b not in dropped]
    detail: dict = {}
    fixed = ctx.plan.get("fixed", False)
    if ctx.masters or boxes or fixed:
        detail = attempt(shot_detail.analyze, path, info, start, bound, ctx.masters, boxes, fixed) or {
            "note": "未能取得局部特征，请人工回放"}
    if dropped:
        detail["note"] = "原选框位于返工段附近，请在未替换的画面重新框选。" + detail.get("note", "")
    detail.update(regions=boxes, dialogue=enabled)
    checks = detail.setdefault("checks", {})
    if enabled:
        demux = "matroska" if path.suffix.lower() in (".webm", ".mkv") else "mov"
        if start or end < (info.get("video_duration_ms") or end):
            sync = attempt(shot_sync.check, info, path, demux, True, interval=(start, bound))
        elif not sync or sync["state"] == "na":
            sync = attempt(shot_sync.check, info, path, demux, True)
        checks["av_sync"] = sync or vision.unknown("未能比对本镜原声，请手动听看")
    return detail


def _add_detail(detail, ranges):
    labels = {"camera": "固定机位疑似漂移", "identity": "面部匹配连续偏低", "prop": "道具局部特征变化", "outfit": "衣料局部特征变化"}
    for code, item in detail["checks"].items():
        for event in item.get("events", []):
            area = next((r for r in ranges if r["start_ms"] <= event["start_ms"]
                         and r["end_ms"] >= event["end_ms"]), None)
            if area is None:
                area = dict(**event, kind="detail", evidence=labels[code]+"，请排除遮挡或光效")
                ranges.append(area)
            area.setdefault("checks", []).append("detail_"+code)


def inspect(job, path, ctx, *, intent=None, regions=None, dialogue=None, sync=None):
    started = time.monotonic()
    info = vision.probe(path)
    fps, count = info.get("fps"), info.get("frames")
    duration = info.get("video_duration_ms") or info.get("duration_ms")
    if not duration or duration <= 0 or not info["has_video"]:
        return None
    trim_in, trim_out = ctx.plan["trim"]
    start, end = max(0, trim_in or 0), min(duration, trim_out or duration)
    if end <= start:
        return None
    found = attempt(continuity_scan.scan, path, info)
    # 必须在实际使用的区间内看到两次切点，不能从已裁掉的画面借锚帧。
    ranges = [s for s in (found or []) if start <= s["start_ms"]
              and (s["end_ms"] <= end or end == duration and s["end_frame"] == count)]
    previous = _baseline(job, ctx, intent)
    window = None
    if intent and fps:
        window = continuity_scan.interval(intent["start_frame"], intent["end_frame"], fps)
    focus = window or (ranges[0] if ranges else None)
    mid = (focus["start_ms"]+focus["end_ms"])//2 if focus else (start+end)//2
    times = sorted({start+round((end-start)*.08), min(end-1, max(start, mid)), start+round((end-start)*.92)})
    # 优先给模型看突变内部，避免只描述正常的开头和结尾。原版与补拍使用相同观察点。
    if focus:
        times = [min(end-1, max(start, mid))]
    if previous and previous.get("times_ms") and previous["duration_ms"] == duration:
        # 同一组缺陷修复前后取相同位置，同时保证返工选区至少有一个采样点。
        points = previous["times_ms"]
        if window and any(window["start_ms"] <= t < window["end_ms"] for t in points):
            times = points
    result = attempt(vision.compare, ctx, path, times) or {
        "checks": {k: vision.unknown("本次取帧或视觉比对失败，请重试") for k in vision.NAMES},
        "times_ms": times, "sides_ms": {}}
    checks = result["checks"]
    light = result.get("lighting")
    if light and light["conflict"]:
        values, refs = light["samples"], list(light["references"].values())
        note = (f"本镜两侧亮度 {min(values)}–{max(values)}，场景母版及同场邻镜为 "
                f"{min(refs)}–{max(refs)}（满量程 255），请排除遮挡或有意变光")
        checks["scene"] = dict(state="risk", frame=1, evidence=note, reference="scene")
        if len(values) >= 3:
            ranges.append(dict(start_ms=start, end_ms=end, kind="lighting", evidence="整镜多处光照差异明显"))
    for code, item in checks.items():
        if not item.get("frame"):
            continue
        t = times[item["frame"]-1]
        item["time_ms"] = t
        if item["state"] == "clear" and any(
                r["kind"] in ("insert", "lighting") and r["start_ms"] <= t < r["end_ms"] for r in ranges):
            # 视觉模型可能描述了参考图而非待查帧。遇到独立的突变证据，不能据此报一致。
            item.update(vision.unknown("画面存在明显差异，抽查不足以排除错接，请回放核实"))
        if item["state"] != "risk":
            continue
        area = next((r for r in ranges if r["start_ms"] <= t < r["end_ms"]), None)
        if not area:
            area = dict(start_ms=max(start, t-350), end_ms=min(end, t+400), kind="visual",
                        evidence="抽帧疑点附近，需核实实际边界")
            ranges.append(area)
        area.setdefault("checks", []).append(code)
    detail = _detail(ctx, path, info, start, end, previous, window, regions, dialogue, sync)
    result["detail"] = detail
    _add_detail(detail, ranges)
    combined = {**checks, **{"detail_"+k: v for k, v in detail["checks"].items()}}
    ranges.sort(key=lambda r: r["start_ms"])
    limited = found is None or ctx.plan["limits"] or any(k not in result["sides_ms"] for k in ctx.clips)
    action, reason = _verdict(combined, ranges, limited or detail.get("note"))
    if detail["checks"].get("av_sync", {}).get("state") == "risk":
        if not ranges and not any(item["state"] == "risk" for item in checks.values()):
            action, reason = "repair", "请先核对原声与唇动，优先校正音轨并保留画面"
        else:
            reason += "。另请核对对白音轨"

    if window:
        # “未复现”只指旧疑点，不表示所有维度正常。
        def overlaps(r):
            return r["start_ms"] < window["end_ms"] and r["end_ms"] > window["start_ms"]
        prior = [s for s in previous["ranges"] if overlaps(s)] if previous else []
        codes = {c for s in prior for c in s.get("checks", [])}
        matched = bool(prior and found is not None and previous and previous.get("model_key") == result.get("model_key")
                       and previous["times_ms"] == times and previous["sides_ms"] == result["sides_ms"]
                       and all(combined.get(c, {}).get("state") == "clear" for c in codes)
                       and all(any(b in previous["detail"]["regions"] and "detail_"+b["kind"] == c
                                   for b in detail["regions"]) for c in codes if c in ("detail_prop", "detail_outfit")))
        outcome = "risk" if any(overlaps(s) for s in ranges) else "not_reproduced" if matched else "unclear"
        result["recheck"] = dict(**window, source_job_id=intent["source_job_id"], outcome=outcome,
                                 prior_count=len(prior), comparable=bool(previous))
    return dict(result, context_key=ctx.key, plan=ctx.plan, ranges=ranges, complete_scan=found is not None,
                frame_count=count, fps=fps, duration_ms=duration, recommendation=action, reason=reason,
                checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                elapsed_ms=round((time.monotonic()-started)*1000))


def collect(job, manifest, proof, quality=None):
    if not job["shot_id"]:
        return {}
    ctx = continuity_context.build(job, encode=True)
    if not ctx:
        return {}
    out = {}
    for i, sha in enumerate(proof.digests):
        if sha and media_index(manifest, "video", index=i) is not None:
            path = jobfiles.resolve_artifact(manifest[i]["path"])
            sync = next((r["checks"].get("av_sync") for r in (quality or {}).get("reports", [])
                         if r["index"] == i and r["sha256"] == sha), None)
            report = attempt(inspect, job, path, ctx, sync=sync) if path else None
            if report:
                out[str(i)] = dict(report, index=i, version=proof.version, sha256=sha)
    return out if proof.matches(manifest) else {}


def visible(job, state, cache):
    saved = _saved(job)
    if not saved or job["status"] != "succeeded":
        return []
    if "ctx" not in cache:
        cache["ctx"] = attempt(continuity_context.build, job)
    ctx = cache["ctx"]
    proof = fingerprint(state.manifest)
    result = []
    for i, sha in enumerate(proof.digests):
        item = saved.get(str(i))
        if not isinstance(item, dict):
            continue
        if (not ctx or not sha or item.get("sha256") != sha or item.get("version") != state.version
                or item.get("context_key") != ctx.key or item.get("index") != i):
            result.append({"index": i, "stale": True})
        else:
            result.append(item)
    return result


def recheck(shot_id, body, user):
    selected = Selection.load(shot_id, body, user)
    sha = selected.original.sha256()
    job = jobs.get(body.job_id)
    if not job or not original_matches(job, sha, body.artifact_index):
        raise HTTPException(409, "原片与回执不符，请恢复原件")
    ctx = attempt(continuity_context.build, job, encode=True)
    if not ctx:
        raise HTTPException(409, "镜头依据已失效，请刷新后再检查")
    from job_media import is_splice
    intent = json.loads(job["params_json"])["segment"] if is_splice(job) else None
    old = _saved(job).get(str(body.artifact_index)) or {}
    boxes = [r.model_dump() for r in body.regions] if body.regions is not None else None
    dialogue = body.dialogue
    if (old.get("sha256") == sha and old.get("version") == body.expected_artifact_version
            and old.get("context_key") == ctx.key and old.get("detail")):
        if boxes is None:
            boxes = old["detail"]["regions"]
        if dialogue is None and "dialogue" not in body.model_fields_set:
            dialogue = old["detail"]["dialogue"]
    if dialogue is None and "dialogue" in body.model_fields_set:
        dialogue = ctx.plan.get("dialogue", False)
    report = attempt(inspect, job, selected.original.path, ctx, intent=intent, regions=boxes, dialogue=dialogue)
    if not report:
        raise HTTPException(422, "未能检查该版本，请核对视频格式、时长及剪点")
    saved = dict(report, index=body.artifact_index, version=body.expected_artifact_version, sha256=sha)
    after = attempt(continuity_context.build, job)
    if not after or ctx.key != after.key:
        raise HTTPException(409, "母版或邻镜在检查期间发生变化，请重新检查")
    with transaction():
        selected.recheck(body, user["id"])
        if not jobs.save_continuity(job, body.artifact_index, saved):
            raise HTTPException(409, "已有其他检查更新了本版本，请刷新")
    return saved
