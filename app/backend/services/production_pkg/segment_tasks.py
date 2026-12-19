"""本地拼接作业。任务只存业务标识，所有路径均由服务端按归属重新解析。"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from fastapi import HTTPException

import access
import jobfiles
from config import JOBS_DIR
from db import transaction
from repositories.jobs import jobs
from schemas.segment_rework import SegmentPlan

from . import segment_media
from .segment_source import Selection, digest


def input_path(job_id: int) -> Path:
    path = JOBS_DIR.resolve() / str(job_id) / "inputs" / "replacement.mp4"
    if path.resolve() != path:
        raise HTTPException(409, "补拍文件目录异常，请检查输入")
    return path


def task_view(row):
    segment = json.loads(row["params_json"])["segment"]
    return {"job_id": row["id"], "capability": "video", "status": row["status"],
            "progress": row["progress"] or 0, "error": row["error_message"],
            "elapsed_ms": row["elapsed_ms"], "segment": segment}


def _load(job):
    uid = job["created_by"]
    actor = access.recheck_permission(uid, "job:submit")
    access.recheck_permission(uid, "job:read")
    intent = json.loads(job["params_json"])["segment"]
    body = SegmentPlan(job_id=intent["source_job_id"], artifact_index=intent["source_artifact_index"],
                       expected_artifact_version=intent["source_artifact_version"],
                       expected_revision=intent["shot_revision"],
                       **{k: intent[k] for k in ("source_sha256", "start_frame", "end_frame", "fit",
                                                  "replacement_job_id", "replacement_artifact_index",
                                                  "replacement_artifact_version")})
    if not job["shot_id"] or job["rework_of_job_id"] != body.job_id or job["execution_mode"] != "local":
        raise HTTPException(409, "原镜头已删除或输入记录不完整")
    selected = Selection.load(job["shot_id"], body, actor)
    scope = selected.scope
    if (scope.project_id, scope.episode_id, scope.version) != (
            job["project_id"], job["episode_id"], job["source_version"]):
        raise HTTPException(409, "镜头来源已改变，请重新选段")
    selected.original.sha256(body.source_sha256)
    if selected.clip:
        selected.clip.sha256(intent["replacement_sha256"])
        clip = selected.clip.path
    else:
        root = jobs.retry_chain(job["id"])[0] if job["retry_of_job_id"] else job
        if (any(root[k] != job[k] for k in ("project_id", "shot_id", "model_code", "params_json"))
                or root["retry_of_job_id"] is not None):
            raise HTTPException(409, "补拍文件归属已变化")
        clip = input_path(root["id"])
        if not clip.is_file() or digest(clip) != intent["replacement_sha256"]:
            raise HTTPException(409, "暂存片段不可用或已变化，请重新上传")
    return selected, body, intent, clip


def run_splice(job, wid, outputs, command, check, commit, *, inspect_staged=None):
    started = time.monotonic()

    def progress(value):
        check()
        if not jobs.splice_progress(job["id"], wid, value):
            check()

    progress(0.05)
    selected, body, intent, clip = _load(job)
    # 临时文件与正式结果同卷，失败或失去租约时不公布未验证的候选。
    with TemporaryDirectory(dir=outputs, prefix=".work-") as folder, ExitStack() as rollback:
        staged = Path(folder) / "segment.mp4"
        with segment_media.worker_commands(command):
            video, proof = segment_media.replace(selected.original.path, clip, staged, body.start_frame,
                                                 body.end_frame, body.fit, progress)
        progress(0.95)
        if digest(clip) != intent["replacement_sha256"]:
            raise HTTPException(409, "补拍片段已变化，请重新核对")
        sha = digest(staged)
        elapsed = max(1, round((time.monotonic() - started) * 1000))
        params = {**video.describe(), "video_codec": "h264", "shot_revision": body.expected_revision,
                  "filename": staged.name, "sha256": sha, "bytes": staged.stat().st_size,
                  "segment": {**intent, **proof, "processing_ms": elapsed}}
        target = outputs / staged.name
        if inspect_staged:
            inspect_staged(staged, intent)
            check()
            if digest(staged) != sha:
                raise HTTPException(409, "待送审视频在质检时发生变化")
        with transaction():
            check()
            selected.recheck(body, job["created_by"])
            jobs.finish_splice(job["id"], wid, params)
            os.link(staged, target)
            rollback.callback(target.unlink, missing_ok=True)
            commit(jobfiles.relative(target), elapsed, sha)
        rollback.pop_all()
    if selected.clip is None:
        try:
            clip.unlink(missing_ok=True)
        except OSError:
            pass  # 已提交的结果不能因暂存清理失败而被改判。
