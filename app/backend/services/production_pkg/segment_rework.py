"""选区首尾帧、短片选择和无损整镜候选登记。原片及审核签字均只读。"""
from contextlib import ExitStack, contextmanager
import errno
from collections.abc import Iterator
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

import access
import jobfiles
from config import FILES_DIR, JOBS_DIR
from db import transaction
from job_media import SPLICE_MODEL, is_splice
from media_upload import MAX_VIDEO, save_upload
from repositories.jobs import jobs
from schemas.segment_rework import SegmentRange, SegmentReplacement, SegmentTarget
from shot_frame_store import publish_frame
from . import segment_media
from .segment_tasks import input_path, task_view
from .segment_source import (Selection, anchor_name, candidates, digest, source_of,
                             validate_segment_source as validate_segment_source)


@contextmanager
def _staging(root: Path) -> Iterator[Path]:
    try:
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".segment-", dir=root) as folder:
            yield Path(folder)
    except FileNotFoundError as exc:
        raise HTTPException(409, "原件已不可用，请重新核对版本") from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "磁盘空间不足，无法保存片段返工结果") from exc
        raise HTTPException(500, "读写片段失败，请检查存储目录") from exc


def describe(shot_id: int, body: SegmentTarget, user) -> dict:
    selected = Selection.load(shot_id, body, user)
    sha = selected.original.sha256()
    info = segment_media.inspect(selected.original.path)
    choices = candidates(selected.scope, body, sha, info.frames)
    selected.recheck(body, user["id"])
    return {"shot_id": shot_id, "job_id": body.job_id, "artifact_index": body.artifact_index,
            **info.describe(), "source_sha256": sha, "replacement_jobs": choices}


def anchors(shot_id: int, body: SegmentRange, user) -> dict:
    selected = Selection.load(shot_id, body, user)
    source = source_of(shot_id, body)
    with _staging(FILES_DIR) as folder, ExitStack() as rollback:
        selected.original.sha256(body.source_sha256)
        first, last = segment_media.extract(selected.original.path, body.start_frame, body.end_frame, folder)
        head = anchor_name(source, body.start_frame, first)
        tail = anchor_name(source, body.end_frame - 1, last)
        with transaction():
            selected.recheck(body, user["id"])
            pid = selected.scope.project_id
            start = publish_frame(first, pid, rollback, name=head)
            end = start if first == last else publish_frame(last, pid, rollback, name=tail)
        rollback.pop_all()
    return {"first_frame_image": start, "last_frame_image": end,
            "first_frame_url": f"/files/{start}", "last_frame_url": f"/files/{end}",
            "start_frame": body.start_frame, "end_frame": body.end_frame}


def tasks(shot_id, user):
    project = access.ensure_by("shot", shot_id, user, "write", "镜头")
    return {"items": [task_view(row) for row in jobs.splice_tasks(project["id"], shot_id)]}


def _reuse(saved, selected: Selection, uid: int, intent: dict) -> dict:
    scope = selected.scope
    expected = {"project_id": scope.project_id, "shot_id": scope.shot_id,
                "episode_id": scope.episode_id, "source_version": scope.version,
                "capability": "video", "rework_of_job_id": intent["source_job_id"]}
    try:
        if saved["created_by"] != uid or not is_splice(saved):
            raise ValueError
        if saved["superseded_by_job_id"]:
            saved = jobs.retry_chain(saved["id"])[-1]
            if not is_splice(saved):
                raise ValueError
        params = json.loads(saved["params_json"])
        segment = params["segment"]
        if (any(saved[k] != v for k, v in expected.items())
                or any(segment[k] != v for k, v in intent.items())):
            raise HTTPException(409, "该请求已用于其他片段或文件，请重新选择")
        if saved["status"] == "succeeded":
            path = jobfiles.artifact_at(saved["result_paths_json"], 0)
            if (path is None or path != JOBS_DIR.resolve() / str(saved["id"]) / "outputs" / "segment.mp4"
                    or digest(path) != params["sha256"]):
                raise ValueError
    except (KeyError, ValueError, TypeError, OSError) as exc:
        raise HTTPException(409, "返工记录或原件已不可用，请核对原件") from exc
    return {**task_view(saved), "reused": True}


def replace(shot_id: int, body: SegmentReplacement, user) -> dict:
    """提交只暂存上传件和冻结意图。解码、编码与逐帧复核均由合成槽执行。"""
    selected = Selection.load(shot_id, body, user)
    scope, uid = selected.scope, user["id"]
    key = f"segment:{uid}:{shot_id}:{body.request_key}"
    with _staging(JOBS_DIR) as folder, ExitStack() as rollback:
        selected.original.sha256(body.source_sha256)
        clip = folder / "replacement.mp4"
        if selected.clip:
            sha = selected.clip.sha256()
        else:
            assert body.file is not None
            sha = save_upload(body.file, clip, MAX_VIDEO, f"替换视频过大，最大 {MAX_VIDEO // 1024**2} MiB")
        intent = {"source_job_id": body.job_id, "source_artifact_index": body.artifact_index,
                  "source_artifact_version": body.expected_artifact_version, "source_sha256": body.source_sha256,
                  "shot_revision": body.expected_revision, "start_frame": body.start_frame, "end_frame": body.end_frame,
                  "replacement_job_id": body.replacement_job_id, "replacement_sha256": sha,
                  "replacement_artifact_index": body.replacement_artifact_index,
                  "replacement_artifact_version": body.replacement_artifact_version, "fit": body.fit}
        with transaction():
            selected.recheck(body, uid)
            saved = jobs.by_key(key)
            if saved is None:
                if not selected.clip:
                    with clip.open("rb") as stream:
                        if stream.read(8)[4:] != b"ftyp":
                            raise HTTPException(422, "请上传 H.264 MP4 短片")
                if sha == body.source_sha256:
                    raise HTTPException(422, "补拍片段与原片相同")
                saved = jobs.create(dict(project_id=scope.project_id, episode_id=scope.episode_id,
                    shot_id=shot_id, created_by=uid, capability="video", kind="video_local",
                    execution_mode="local", provider_code="ffmpeg", model_code=SPLICE_MODEL,
                    source_version=scope.version, idempotency_key=key, rework_of_job_id=body.job_id,
                    prompt_snapshot=f"局部返工 · 原片 #{body.job_id} · 第 {body.start_frame + 1}–{body.end_frame} 帧",
                    params={"segment": intent}))
                if not selected.clip:
                    target = input_path(saved["id"])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.link(clip, target)
                    rollback.callback(target.unlink, missing_ok=True)
                result = {**task_view(saved), "reused": False}
            else:
                result = None
        rollback.pop_all()
        return result or _reuse(saved, selected, uid, intent)
