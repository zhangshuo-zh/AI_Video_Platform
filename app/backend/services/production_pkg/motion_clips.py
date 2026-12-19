"""动作库只提供原件回看和时长参考，不能给生成作业注入本地文件。"""
from fastapi import HTTPException

import access
import jobfiles
from artifact_fingerprint import fingerprint, original_matches
from db import transaction
from motion_library import BY_CODE
from repositories import motion_clips as clips
from repositories.jobs import jobs
from services.artifact_state import media_index
from . import segment_media
from .segment_source import Selection, _path


def save(shot_id, body, user):
    selected = Selection.load(shot_id, body, user)
    source = selected.original
    source.sha256(body.source_sha256)
    row = jobs.get(body.job_id)
    if not row or not original_matches(row, body.source_sha256, body.artifact_index):
        raise HTTPException(409, "原件与作业回执不符")
    info = segment_media.inspect(source.path)
    if body.end_frame > info.frames:
        raise HTTPException(422, "动作选段超出视频")
    with transaction():
        selected.recheck(body, user["id"])
        key = clips.save(selected.scope.project_id, shot_id, user["id"], body, info)
    return {"id": key}


def listing(shot_id, before, code, user):
    pid = access.ensure_by("shot", shot_id, user, "read", "镜头")["id"]
    if code and code not in BY_CODE:
        raise HTTPException(422, "未知动作类型")
    rows = clips.page(pid, before, code)
    return dict(items=[dict(row) for row in rows[:30]], before=rows[29]["id"] if len(rows) > 30 else None)


def source_file(shot_id, clip_id, user):
    pid = access.ensure_by("shot", shot_id, user, "read", "镜头")["id"]
    row = clips.get(pid, clip_id)
    if not row:
        raise HTTPException(404, "未找到动作片段")
    manifest = jobfiles.artifacts(row["result_paths_json"])
    i = row["artifact_index"]
    if row["status"] != "succeeded" or media_index(manifest, "video", index=i) is None:
        raise HTTPException(409, "原片已不可用")
    path = _path(row["job_id"], manifest[i])
    proof = fingerprint(manifest)
    if (not path or row["artifact_version"] != proof.version or
            proof.digests[i] != row["source_sha256"] or not proof.matches(manifest)):
        raise HTTPException(409, "原片或选件已更换，请重新选段")
    return path


def remove(shot_id, clip_id, user):
    with transaction():
        access.recheck_permission(user["id"], "job:read")
        actor = access.recheck_permission(user["id"], "job:submit")
        pid = access.ensure_by("shot", shot_id, actor, "write", "镜头")["id"]
        if not clips.remove(pid, clip_id):
            raise HTTPException(404, "未找到动作片段")
    return {"removed": True}
