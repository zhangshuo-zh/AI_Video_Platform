"""片段读取、生成与交付共用来源核对。耗时媒体操作在事务外，提交时仅复核元数据。"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from fastapi import HTTPException
from pydantic import ValidationError

import access
import jobfiles
from config import FILES_DIR, JOBS_DIR
from file_state import file_sha256, unchanged
from job_media import is_splice
from repositories.content import shots
from repositories.jobs import jobs
from schemas.segment_rework import SegmentRange, SegmentPlan, SegmentSource, SegmentTarget
from . import segment_media
from ..artifact_state import artifact_version_of_manifest, load_artifact_states, media_index
from ..jobs_pkg.source import shot_source_version


def digest(path: Path) -> str:
    return file_sha256(path, verify=True)


def source_of(shot_id: int, body: SegmentRange) -> SegmentSource:
    fields = body.model_dump(include=set(SegmentRange.model_fields))
    return SegmentSource(shot_id=shot_id, **fields)


@dataclass(frozen=True)
class Scope:
    shot_id: int
    project_id: int
    episode_id: int
    version: str


def _scope(shot_id: int, target: SegmentTarget, actor) -> Scope:
    project = access.ensure_by("shot", shot_id, actor, "write", "镜头")
    shot = shots.get(shot_id)
    if not shot or shot["revision"] != target.expected_revision:
        raise HTTPException(409, "镜头已更新，请刷新后重新选择片段")
    return Scope(shot_id, project["id"], shot["episode_id"], shot_source_version(shot))


@dataclass(frozen=True)
class Artifact:
    path: Path
    stamp: os.stat_result
    imported_digest: str | None

    def verify(self, other: "Artifact") -> None:
        if (self.path != other.path or self.imported_digest != other.imported_digest
                or not unchanged(self.stamp, other.stamp)):
            raise HTTPException(409, "视频已改变，请重新选择版本")

    def sha256(self, expected: str | None = None) -> str:
        try:
            actual = digest(self.path)
        except OSError as exc:
            raise HTTPException(409, "原件已不可用，请重新核对版本") from exc
        if (expected and expected != actual) or (self.imported_digest and self.imported_digest != actual):
            raise HTTPException(409, "视频内容摘要已改变，请重新核对原件")
        return actual


def _marker(job: sqlite3.Row) -> SegmentSource | None:
    try:
        return SegmentSource.model_validate_json(job["segment_source_json"])
    except (TypeError, ValidationError):
        return None


def _path(job_id: int, item: dict) -> Path | None:
    relative = item["path"].replace("\\", "/")
    path = jobfiles.resolve_artifact(relative)
    root = JOBS_DIR.resolve()
    if path is None or path != root / relative or not path.is_relative_to(root / str(job_id)):
        return None
    return path


def _artifact(scope: Scope, job_id: int, index: int, version: str,
              marker: SegmentSource | None = None) -> Artifact:
    job = jobs.get(job_id)
    if (not job or job["project_id"] != scope.project_id or job["episode_id"] != scope.episode_id
            or job["capability"] != "video" or job["status"] != "succeeded"):
        raise HTTPException(404, "未找到可用的镜头视频")
    if marker is None:
        if job["shot_id"] != scope.shot_id:
            raise HTTPException(404, "未找到可用的镜头视频")
    elif (job["shot_id"] is not None or _marker(job) != marker or job["source_version"] != scope.version):
        raise HTTPException(409, "请选择与当前镜头、原版和帧区间一致的独立片段作业")
    if job["source_version"] and job["source_version"] != scope.version:
        raise HTTPException(409, "视频依据的镜头内容已过期，请先核对当前版本")
    if marker is not None:
        # 原片即使被驳回也允许手动返工。接入的补拍片段必须仍是可用选件。
        state = load_artifact_states([job], project_id=scope.project_id)[job_id]
        if state.block_reason or state.media_index != index:
            raise HTTPException(409, state.block_reason or "补拍片段的选件已变化，请重新选择")
    manifest = jobfiles.artifacts(job["result_paths_json"])
    if (artifact_version_of_manifest(manifest) != version
            or media_index(manifest, "video", index=index) is None):
        raise HTTPException(409, "产物已变化或所选视频不可用，请重新选择")
    path = _path(job_id, manifest[index])
    if path is None:
        raise HTTPException(409, "视频产物路径异常，请检查原件")
    imported = None
    if job["provider_code"] == "local-import" or is_splice(job):
        try:
            imported = json.loads(job["params_json"])["sha256"]
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(409, "原件导入记录不完整") from exc
    try:
        return Artifact(path, path.stat(), imported)
    except OSError as exc:
        raise HTTPException(409, "原件已不可用，请重新核对版本") from exc


@dataclass(frozen=True)
class Selection:
    scope: Scope
    original: Artifact
    clip: Artifact | None = None

    @classmethod
    def load(cls, shot_id: int, body: SegmentTarget, actor) -> "Selection":
        scope = _scope(shot_id, body, actor)
        original = _artifact(scope, body.job_id, body.artifact_index, body.expected_artifact_version)
        clip = None
        if isinstance(body, SegmentPlan) and body.replacement_job_id is not None:
            assert body.replacement_artifact_index is not None and body.replacement_artifact_version is not None
            clip = _artifact(scope, body.replacement_job_id, body.replacement_artifact_index,
                             body.replacement_artifact_version, source_of(shot_id, body))
        return cls(scope, original, clip)

    def recheck(self, body: SegmentTarget, uid: int) -> None:
        access.recheck_permission(uid, "job:read")
        current = Selection.load(self.scope.shot_id, body, access.recheck_permission(uid, "job:submit"))
        if current.scope != self.scope:
            raise HTTPException(409, "镜头资料已改变，请刷新后重新选择片段")
        self.original.verify(current.original)
        if self.clip and current.clip:
            self.clip.verify(current.clip)


def candidates(scope: Scope, target: SegmentTarget, sha: str, frames: int) -> list[dict]:
    choices = []
    matches = []
    for job in jobs.segment_candidates(project_id=scope.project_id, episode_id=scope.episode_id,
                                       source_job_id=target.job_id, source_version=scope.version):
        marker = _marker(job)
        if (not marker or marker.shot_id != scope.shot_id or marker.source_sha256 != sha
                or marker.end_frame > frames
                or marker.model_dump(include=set(SegmentTarget.model_fields)) != target.model_dump()):
            continue
        matches.append((job, marker))
    states = load_artifact_states((row for row, _ in matches), project_id=scope.project_id)
    for job, marker in matches:
        state = states[job["id"]]
        index = state.media_index
        if not state.block_reason and index is not None and _path(job["id"], state.manifest[index]) is not None:
            choices.append({"job_id": job["id"], "artifact_index": index,
                            "artifact_version": state.version,
                            "start_frame": marker.start_frame, "end_frame": marker.end_frame})
    return choices


def anchor_name(source: SegmentSource, frame: int, png: Path) -> str:
    # 内容、镜头、原版、选区和帧号一起参与命名，避免拿上一段的尾帧误交新任务。
    payload = json.dumps([source.model_dump(), frame, digest(png)], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest() + ".png"


def validate_segment_source(source: dict, actor, first_frame_image: str,
                            last_frame_image: str | None = None) -> tuple[str, dict]:
    """入队前在事务外调用，返回镜头内容指纹和实际视频规格。"""
    try:
        marker = SegmentSource.model_validate(source)
    except ValidationError as exc:
        raise HTTPException(422, "片段来源参数有误") from exc
    selection = Selection.load(marker.shot_id, marker, actor)
    selection.original.sha256(marker.source_sha256)
    info = segment_media.inspect(selection.original.path)
    segment_media.check_range(info, marker.start_frame, marker.end_frame)
    refs = [(first_frame_image, marker.start_frame)]
    if last_frame_image is not None:
        refs.append((last_frame_image, marker.end_frame - 1))
    for rel, frame in refs:
        if not rel or not re.fullmatch(rf"shots/{selection.scope.project_id}/[a-f0-9]{{64}}\.png", rel):
            raise HTTPException(422, "请使用当前选区导出的首尾帧")
        path = FILES_DIR.resolve() / rel
        try:
            valid = path.resolve() == path and path.is_file() and path.name == anchor_name(marker, frame, path)
        except (RuntimeError, OSError):
            valid = False
        if not valid:
            raise HTTPException(409, "首尾帧与所选片段不符，请重新提取")
    selection.recheck(marker, actor["id"])
    return selection.scope.version, info.describe()
