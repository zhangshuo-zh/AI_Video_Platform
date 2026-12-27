"""按需检查一版成片。读取与复核均重验产物，耗时操作不持有数据库写锁。"""
from __future__ import annotations

import json
from threading import BoundedSemaphore

import jobfiles
from artifact_fingerprint import original_matches
from repositories import composition_quality as reports
from repositories.jobs import jobs
from services.artifact_state import load_artifact_states
from services.media_selection import matches_output

from services import vision_ollama
from . import quality_scan, timing, validators, visual_inference, visual_plan, visual_report, visual_references, visual_regions
from . import visual_feedback, visual_fusion
from .encoding import snapshot_digest
from .subtitles import end_limit
from .quality_rules import LIMIT, Report
from .service import CompositionConflict, CompositionInvalid

_SLOT = BoundedSemaphore(1)
_STALE = "成片、报告或复核状态已变更，请重新打开交付质检"


def _snapshot(row):
    return snapshot_digest({"rules": 1, **{k: row[k] for k in (
        "id", "project_id", "episode_id", "version", "job_id", "output_path", "bytes", "sha256",
        "timeline_json", "params_json")}})


def report_matches(row, snapshot, output_sha256):
    """工作台摘要与打开报告时使用同一版规则和源片快照。"""
    return output_sha256 == row["sha256"] and snapshot == _snapshot(row)


def verified_output(row):
    job = jobs.get(row["job_id"]) if row["job_id"] else None
    if (not job or job["status"] != "succeeded" or not row["sha256"] or not row["output_path"]
            or job["project_id"] != row["project_id"] or job["episode_id"] != row["episode_id"]):
        raise CompositionConflict("这版尚无可检查的成片，请先核对合成作业")
    state = load_artifact_states([job], project_id=row["project_id"], verify=True)[job["id"]]
    if (matches_output(state, row) and state.media_sha256 and state.media_index is not None
            and original_matches(job, state.media_sha256, state.media_index)):
        try:
            path = jobfiles.resolve_artifact(row["output_path"])
            if path is not None and path.is_file() and path.stat().st_size == row["bytes"]:
                return path, state
        except OSError:
            pass
    raise CompositionConflict("成片文件缺失或内容与登记不符，请恢复原文件或重新合成，再做检查")


def _output(row):
    return verified_output(row)[0]


def checked_report(row, record):
    if not record:
        return None
    if not report_matches(row, record["snapshot"], record["output_sha256"]):
        raise CompositionConflict("成片快照或质检规则已更新，请重新检查")
    return {**json.loads(record["report_json"]),
            **{k: record[k] for k in ("checked_at", "confirmed_at", "reason", "token")}}


def _view(row, record):
    result = {k: row[k] for k in ("project_id", "episode_id", "job_id", "sha256", "version")}
    result.update(composition_id=row["id"], report=None)
    if record:
        result["report"] = checked_report(row, record)
        visual = result["report"].get("visual")
        if visual and visual.get("fusion"):
            visual["review"] = visual_feedback.queue(visual, previous_visual(row), row["version"]-1)
    return result


def previous_visual(row):
    prior = reports.previous_version(row) if row["version"] > 1 else None
    if prior and prior["snapshot"] == _snapshot(prior):
        old_report = json.loads(prior["report_json"])
        if not old_report["truncated"]:
            return old_report.get("visual")
    return None


def latest(row):
    record = reports.latest(row["id"])
    if record:
        _output(row)
    return _view(row, record)


def frozen_inputs(row):
    try:
        timeline = json.loads(row["timeline_json"])
        params = json.loads(row["params_json"])
        if (timeline["project_id"] != row["project_id"] or timeline["episode"]["id"] != row["episode_id"]
                or not isinstance(params, dict)):
            raise ValueError
        timing.check_snapshot(timeline)
        return timeline, params
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise CompositionConflict("冻结时间线不完整或与本集不符，请核对工程后重新合成") from exc


def _inspect(row, path):
    timeline, params = frozen_inputs(row)
    report = Report()
    report.checked("integrity", "成片 SHA-256、字节数与冻结素材已核对")
    try:
        validators.verify_inputs(timeline, probe=False)
    except validators.MediaInvalid as exc:
        report.checked("integrity", "成片摘要相符，工程来源异常")
        report.add("integrity", "sources", "冻结素材校验失败", exc.message, error=True)
    report.cuts(timeline)
    try:
        info = validators.inspect(path, demuxer="mov", timings=True)
    except validators.MediaInvalid as exc:
        raise CompositionConflict("无法读取成片媒体信息，请检查文件和 FFprobe 后重试") from exc
    try:
        validators.check_video_format(info)
        if not info["duration_ms"]:
            raise validators.MediaInvalid("没有有效片长")
    except validators.MediaInvalid:
        report.add("integrity", "format", "成片格式异常", "未取得完整的 H.264 MP4 视频信息。", error=True)
    else:
        if any(params.get(k) and info[k] != params[k] for k in ("width", "height")):
            report.add("integrity", "size", "画幅与合成设置不符", "请核对目标分辨率。", error=True)
        report.subtitles(timeline, end_limit(info))
        report.media(timeline, params, info, quality_scan.scan(path, info))
    return report.export()


def run(row, user_id):
    if not _SLOT.acquire(blocking=False):
        raise CompositionConflict("本机正在检查另一版成片，请稍后重试")
    try:
        previous = reports.latest(row["id"])
        path = _output(row)
        report = _inspect(row, path)
        if previous and previous["snapshot"] == _snapshot(row):
            visual = json.loads(previous["report_json"]).get("visual")
            if visual:
                report = visual_report.combine(report, visual)
        _output(row)
        saved = reports.save(row, user_id, _snapshot(row), report, previous)
        if not saved:
            raise CompositionConflict(_STALE)
        return _view(row, saved)
    except quality_scan.ScanUnavailable as exc:
        raise CompositionConflict(str(exc)) from exc
    except OSError as exc:
        raise CompositionConflict("读取成片或临时文件失败，请检查存储后重试") from exc
    finally:
        _SLOT.release()


def _visual_plan(row, record):
    current = _view(row, record)["report"]
    if (not current or not current["metrics"].get("decoded") or current["errors"]
            or current["warnings"] - (current.get("visual") or {}).get("risks", 0) > LIMIT):
        raise CompositionConflict("请先完成本版技术检查并修复异常")
    timeline, _ = frozen_inputs(row)
    return current, visual_plan.plan(timeline, current["metrics"])


def visual_options(row, can_run: bool):
    from urllib.parse import urlsplit

    report, groups = _visual_plan(row, reports.latest(row["id"]))
    _output(row)
    models = vision_ollama.local_vision_models() if groups and can_run else {}
    for group in groups:
        group["subjects"] = visual_regions.subjects(group)
        group.pop("targets")
    return {"token": report["token"], "groups": groups, "max_groups": LIMIT,
            "models": [{"key": key, "name": name, "port": urlsplit(endpoint).port}
                       for key, (endpoint, name) in models.items()]}


def _group(plan, key):
    result = next((g for g in plan if g["key"] == key), None)
    if not result:
        raise CompositionInvalid("该组镜头不在本版抽检计划中")
    return result


def reference_options(row, key):
    report, plan = _visual_plan(row, reports.latest(row["id"]))
    group = _group(plan, key)
    with vision_ollama.vision_slot():
        options = visual_references.preview_group(row["project_id"], group)
    return {"token": report["token"], "key": key, **options}


def inspect_group(row, user_id, token, key, model_key, reference_keys=(), region=None, adaptive=None):
    if not _SLOT.acquire(blocking=False):
        raise CompositionConflict("本机正在检查成片，请稍后重试")
    try:
        previous = reports.latest(row["id"])
        report, plan = _visual_plan(row, previous)
        if token != report["token"]:
            raise CompositionConflict(_STALE)
        group = _group(plan, key)
        path = _output(row)
        visual = report.get("visual") or {"groups": [], "total": len(plan)}
        if region is not None:
            visual["groups"] = [visual_plan.with_subjects(g, group) if g["key"] == key else g
                                for g in visual["groups"]]
        history = visual["groups"] if region is None else visual.get("regions", [])
        if not any(g["key"] == key and (region is None or g["region"]["asset_id"] == region.asset_id)
                   for g in history):
            if report["truncated"]:
                raise CompositionConflict("提示列表已截断，请先复查已有组或修复后重新合成")
            if len(history) >= LIMIT:
                raise CompositionConflict(f"每版每种模式最多保留 {LIMIT} 组检查，请选择已有组复查")
        refs = visual_references.resolve(row["project_id"], group, reference_keys)
        requested = region
        if adaptive:
            if not requested:
                raise CompositionInvalid("按需检查须指定局部范围")
            region = visual_fusion.adaptive_step(history, group, requested, visual_references.receipt(refs), model_key)
            if adaptive == "supplement" and (region != requested or report["truncated"]):
                raise CompositionConflict("当前没有可追加的局部检查，请重新核对报告")
            if region is None:
                return {**_view(row, previous), "adaptive": {"action": "reuse", "next": None, "elapsed_ms": 0}}
        result = (visual_inference.inspect(path, group, model_key, refs) if region is None
                  else visual_regions.inspect(path, group, model_key, refs, region))
        _output(row)
        if refs:
            visual_references.resolve(row["project_id"], group, reference_keys)
        data = json.loads(previous["report_json"])
        data.setdefault("technical_checked_at", previous["checked_at"])
        saved = reports.save(row, user_id, _snapshot(row), visual_report.combine(data, visual, result), previous)
        if not saved:
            raise CompositionConflict(_STALE)
        view = _view(row, saved)
        if adaptive:
            action = visual_fusion.view_of(result)
            fresh = view["report"]
            follow = (action == "full" and not fresh["truncated"] and
                      visual_fusion.adaptive_step(fresh["visual"]["regions"], group, requested,
                                                 result["references"], model_key) == requested)
            view["adaptive"] = {"action": action, "next": "supplement" if follow else None,
                                "elapsed_ms": result["elapsed_ms"]}
        return view
    finally:
        _SLOT.release()


def review_item(row, user_id, request):
    previous = reports.latest(row["id"])
    current = _view(row, previous)["report"]
    if not current or current["token"] != request.token or current["confirmed_at"]:
        raise CompositionConflict(_STALE)
    if current["errors"] or current["truncated"] or not current.get("visual", {}).get("fusion"):
        raise CompositionConflict("请先完成技术检查并取得完整的视觉证据")
    _output(row)
    data = json.loads(previous["report_json"])
    updated = visual_feedback.record(data["visual"], request, user_id)
    merged = visual_report.combine(data, updated)
    if merged["truncated"]:
        raise CompositionConflict("添加这项提示会超出报告上限，请先处理已有疑点")
    saved = reports.feedback(row, previous, merged)
    if not saved:
        raise CompositionConflict(_STALE)
    return _view(row, saved)


def confirm(row, user_id, token, reason, *, asset_read=True):
    if not reason.strip():
        raise CompositionInvalid("请简述复核结论")
    report = latest(row)["report"]
    if not report or report["token"] != token or report["confirmed_at"]:
        raise CompositionConflict(_STALE)
    if report.get("visual") and not asset_read:
        raise CompositionConflict("请由具备资产读取权限的审核人复核视觉结果")
    if report["errors"] or not report["warnings"] or report["truncated"]:
        raise CompositionConflict("仅可复核完整且只有提示的报告，异常请修复后重检")
    try:
        validators.verify_inputs(frozen_inputs(row)[0], probe=False)
    except validators.MediaInvalid as exc:
        raise CompositionConflict("冻结素材已变更，请重新检查") from exc
    saved = reports.confirm(row, token, user_id, reason.strip())
    if not saved:
        raise CompositionConflict(_STALE)
    return _view(row, saved)
