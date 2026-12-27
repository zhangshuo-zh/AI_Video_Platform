"""交付中心。重活在事务外，最终登记前复核签字、质检、素材和权限。"""
from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Literal

from pydantic import BaseModel, Field

import access
import config
from db import transaction
from repositories import composition_quality, deliveries
from repositories.compositions import compositions
from repositories.jobs import jobs
from repositories.projects import projects
from repositories.reviews import reviews

from . import delivery_media as media
from . import quality, validators
from .encoding import snapshot_digest
from .service import CompositionConflict, CompositionInvalid, CompositionMissing
from .subtitles import end_limit

_BUSY = BoundedSemaphore(1)
_STALE = "所选成片、项目目标、质检或签字已变化，请刷新后核对"
_DAMAGED = "历史交付包缺失或校验不符，请从备份恢复，或另建一个修订版"


class DeliveryRequest(BaseModel):
    model_config = {"extra": "forbid"}
    proof: str = Field(pattern=r"^[0-9a-f]{64}$")
    label: str = Field(default="", max_length=60)
    profiles: list[Literal["landscape", "portrait", "square", "review"]] = Field(default_factory=list, max_length=4)
    subtitles: list[Literal["srt", "vtt"]] = Field(default_factory=list, max_length=2)
    mix: bool = Field(default=False, strict=True)
    stems: list[Literal["original", "dialogue", "narration", "music", "sfx"]] = Field(default_factory=list, max_length=5)
    allow_older: bool = Field(default=False, strict=True)


def _folder(pid, eid=None):
    folder = config.FILES_DIR.resolve() / "delivery" / str(int(pid))
    if eid is not None:
        folder /= str(int(eid))
    if folder.resolve() != folder:
        raise CompositionConflict("交付目录不允许符号链接")
    return folder


def clean(pid, eid=None):
    """集和项目删除后清理对应的派生包，不跟随目录链接。"""
    try:
        root = _folder(pid)
        folders = [_folder(pid, eid)] if eid is not None else list(root.iterdir())
        for folder in folders:
            if not folder.name.isdecimal() or folder.is_symlink() or not folder.is_dir():
                continue
            for path in folder.iterdir():
                if re.fullmatch(r"[a-f0-9]{32}\.zip", path.name) and not path.is_symlink() and path.is_file():
                    path.unlink(missing_ok=True)
            if not any(folder.iterdir()):
                folder.rmdir()
        if not any(root.iterdir()):
            root.rmdir()
    except (OSError, RuntimeError, CompositionConflict):
        pass


def _archive(package):
    key = package["archive_key"]
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise CompositionConflict(_DAMAGED)
    path = _folder(package["project_id"], package["episode_id"]) / (key + ".zip")
    if path.is_symlink():
        raise CompositionConflict(_DAMAGED)
    return path


def _intact(package, *, full=False):
    try:
        path = _archive(package)
        return path.is_file() and path.stat().st_size == package["bytes"] and (
            not full or validators.media_digest(path) == package["sha256"])
    except (OSError, validators.MediaInvalid, CompositionConflict):
        return False


def _record(package):
    manifest = json.loads(package["manifest_json"])
    return {**{k: package[k] for k in ("id", "revision", "composition_id", "bytes", "sha256", "created_at", "created_by")},
            "manifest": manifest, "present": _intact(package)}


def _signatures(row):
    return [list(sign) for sign in reviews.signs("job", row["job_id"])]


def _check(row):
    project = projects.get(row["project_id"])
    if not project:
        raise CompositionMissing("项目已不存在")
    target = project["delivery_mode"]
    timeline, params = quality.frozen_inputs(row)
    mode = params.get("mode") or timeline.get("mode") or "standard"
    latest = deliveries.latest_version(row, mode)
    blocks = []
    if target != mode:
        blocks.append("项目目标为" + ("正式成片" if target == "standard" else "动态故事板") + "，请选择匹配版本")
    before = _signatures(row)
    source, state = quality.verified_output(row)
    if before != _signatures(row):
        raise CompositionConflict(_STALE)
    sign = state.whole_sign
    if not state.whole_approved:
        blocks.append("请先通过本版整片审核")
    pending = deliveries.pending(row["job_id"], state.version, state.media_index)
    if pending:
        blocks.append(f"本版仍有 {pending} 项审核问题未解决")
    record = composition_quality.latest(row["id"])
    report = None
    try:
        report = quality.checked_report(row, record)
    except CompositionConflict:
        blocks.append("质检报告已失效，请重新检查")
    if report is None:
        quality_status = "stale" if record else "unchecked"
        if not record:
            blocks.append("请先运行成片质检")
    elif report["errors"] or report["truncated"] or not report["metrics"].get("decoded"):
        quality_status = "failed"
        blocks.append("请先处理质检异常或未完成的检查")
    elif report["warnings"] and not report.get("confirmed_at"):
        quality_status = "pending"
        blocks.append("请逐项复核质检提示并填写理由")
    else:
        quality_status = "passed"
    info = None if not report else {k: report[k] for k in ("errors", "warnings", "checked_at", "confirmed_at")}
    cues, caption_source = media.captions(timeline)
    metrics = report["metrics"] if report else {}
    limit = end_limit(metrics)
    if cues and limit and any(c["end_ms"] > limit for c in cues):
        caption_source = "invalid"
    if info is not None and report:
        info["metrics"] = {k: metrics[k] for k in ("decoded_frames", "video_duration_ms", "audio_duration_ms",
                            "av_start_ms", "av_end_ms", "fps", "video_codec", "max_db", "mean_db") if k in metrics}
        info["sections"] = {s["key"]: s["status"] for s in report["sections"]}
    proof = snapshot_digest({"composition": row["id"], "latest": latest, "mode": mode, "target": target,
                             "signatures": before, "snapshot": record["snapshot"] if record else None,
                             "report": record["token"] if record else None, "summary": info,
                             "sha256": row["sha256"], "issues": pending})
    status = dict(composition_id=row["id"], project_id=row["project_id"], episode_id=row["episode_id"],
                  sha256=row["sha256"], mode=mode, target=target, latest=latest, signed=state.whole_approved,
                  pending=pending, sign_id=sign["id"] if sign else None, signed_at=sign["signed_at"] if sign else None,
                  quality=info, profiles=media.PROFILES, stems=media.groups(timeline), caption_source=caption_source,
                  cue_count=len(cues), sound=metrics.get("has_audio", bool(timeline.get("audio"))),
                  blockers=blocks, proof=proof, quality_status=quality_status)
    return status, source, timeline, params, metrics, state, before


def desk(row):
    try:
        status = _check(row)[0]
    except CompositionConflict as exc:
        status = dict(composition_id=row["id"], project_id=row["project_id"], episode_id=row["episode_id"],
                      sha256=row["sha256"], blockers=[str(exc)], profiles=media.PROFILES, stems={},
                      quality_status="unavailable")
    return {**status, "history": [_record(p) for p in deliveries.history(row["project_id"], row["episode_id"])]}


def _options(row, request, status):
    if request.proof != status["proof"]:
        raise CompositionConflict(_STALE)
    if status["blockers"]:
        raise CompositionConflict("。".join(status["blockers"]))
    if status["latest"] != row["version"] and not request.allow_older:
        raise CompositionConflict("已有更新版本，请明确确认使用历史成片")
    if (request.mix and not status["sound"]) or set(request.stems) - status["stems"].keys():
        raise CompositionInvalid("本版未包含指定音轨")
    if request.subtitles and status["caption_source"] not in ("burn", "sidecar"):
        raise CompositionInvalid("本版缺少有效的冻结字幕")
    opts = request.model_dump(exclude={"proof", "allow_older"})
    opts["label"] = request.label.strip()
    for name in ("profiles", "stems", "subtitles"):
        opts[name] = sorted(set(opts[name]))
    return opts


def _verify_inputs(timeline):
    try:
        validators.verify_inputs(timeline, probe=False)
    except validators.MediaInvalid as exc:
        raise CompositionConflict("冻结素材或镜头签字已变化，请重新质检") from exc


def _create(row, request, user_id, permission):
    status, source, timeline, params, metrics, state, signs = _check(row)
    options = _options(row, request, status)
    key = snapshot_digest({"proof": request.proof, "options": options})
    old = deliveries.find(key)
    if old:
        if not _intact(old, full=True):
            raise CompositionConflict(_DAMAGED)
        return {**_record(old), "reused": True}
    _verify_inputs(timeline)
    pid, eid = row["project_id"], row["episode_id"]
    folder = _folder(pid, eid)
    folder.mkdir(parents=True, exist_ok=True)
    archive_key = uuid.uuid4().hex
    dest = folder / (archive_key + ".zip")
    revision = deliveries.revision(eid)
    manifest = dict(schema=1, revision=revision, created_at=datetime.now().isoformat(timespec="seconds"),
                    project_id=pid, episode_id=eid, episode_seq=row["episode_seq"], version=row["version"],
                    composition_id=row["id"], job_id=row["job_id"], source_sha256=row["sha256"],
                    mode=status["mode"], latest_at_export=status["latest"], sign_id=status["sign_id"],
                    signed_at=status["signed_at"], quality=status["quality"], caption_source=status["caption_source"],
                    options=options, files=[], shots=[{"seq": s["seq"], "shot_id": s["shot_id"],
                        "job_id": s["video"].get("job_id"), "sha256": s["video"].get("sha256"),
                        "duration_ms": s["duration_ms"]} for s in timeline["shots"]])
    with TemporaryDirectory(dir=folder, prefix=".building-") as temp:
        path = media.build(Path(temp), manifest, source, timeline, params, metrics)
        digest, size = validators.media_digest(path), path.stat().st_size
        final_report = composition_quality.latest(row["id"])
        fresh = compositions.get(row["id"])
        if not fresh or _check(fresh)[0]["proof"] != status["proof"]:
            raise CompositionConflict(_STALE)
        _verify_inputs(timeline)
        # 清理动作只绑定本次已改名的新文件。事务提交成功后才解除。
        with ExitStack() as rollback:
            with transaction():
                access.recheck_permission(user_id, permission)
                access.ensure(access.recheck_permission(user_id, "job:read"), pid, "write")
                project = projects.get(pid)
                current = compositions.get(row["id"])
                job = jobs.get(row["job_id"])
                if (not current or tuple(current) != tuple(fresh) or not job or job["status"] != "succeeded"
                        or not project or project["delivery_mode"] != status["target"]
                        or deliveries.latest_version(row, status["mode"]) != status["latest"]
                        or deliveries.revision(eid) != revision or _signatures(row) != signs
                        or deliveries.pending(row["job_id"], state.version, state.media_index)
                        or composition_quality.latest(row["id"]) != final_report
                        or _folder(pid, eid) != folder or dest.exists() or dest.is_symlink()):
                    raise CompositionConflict(_STALE)
                package = deliveries.insert(manifest, user_id, key, archive_key, digest, size)
                os.rename(path, dest)
                rollback.callback(dest.unlink, missing_ok=True)
            rollback.pop_all()
    return {**_record(package), "reused": False}


def create(row, request, user_id, permission):
    if not _BUSY.acquire(blocking=False):
        raise CompositionConflict("本机正在生成交付包，可稍后在交付历史中查看")
    try:
        return _create(row, request, user_id, permission)
    except validators.MediaInvalid as exc:
        raise CompositionConflict("音轨或视频校验失败，请核对冻结素材和导出规格") from exc
    finally:
        _BUSY.release()


def download(package, row):
    status = _check(row)[0]
    manifest = json.loads(package["manifest_json"])
    if (status["blockers"] or manifest["composition_id"] != row["id"] or manifest["source_sha256"] != row["sha256"]
            or manifest["sign_id"] != status["sign_id"] or manifest["signed_at"] != status["signed_at"]):
        raise CompositionConflict("当前审核或质检状态不允许下载该包，请核对来源版本")
    if not _intact(package, full=True):
        raise CompositionConflict(_DAMAGED)
    return _archive(package), f"EP{manifest['episode_seq']:03d}_v{row['version']}_D{package['revision']:02d}.zip"
