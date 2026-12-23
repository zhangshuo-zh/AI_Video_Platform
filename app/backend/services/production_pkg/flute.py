"""状态图绑定限当前镜头与画风，不污染分镜原始首尾帧。"""
from pathlib import Path

from fastapi import HTTPException

import access
from config import FILES_DIR
from db import transaction
from file_state import file_sha256
from repositories import shot_choices
from repositories.content import shots
from repositories.jobs import jobs
from runners_pkg.inputs import _resolve_input_image
from runners_pkg.protocol import RunnerUnavailable
from schemas.content import ShotExtractFrameIn
from schemas.flute import FLUTE_STATES, flute_stages
from services.artifact_state import load_artifact_states
from services.content_operations import ContentOperationError, extract_shot_frame
from services.jobs_pkg.source import job_source_stale


def _previous(project_id, shot):
    prior = shot_choices.previous(shot)
    if prior is None:
        return None
    video = jobs.working_videos(shot["episode_id"]).get(prior["id"])
    if not video or video["project_id"] != project_id:
        return None
    state = load_artifact_states([video], project_id=project_id)[video["id"]]
    if not state.approved or job_source_stale(video, prior, state=state):
        return None
    return dict(shot_id=prior["id"], revision=prior["revision"], job_id=video["id"],
                index=state.media_index, version=state.version, review_id=state.binding["review_id"],
                out_ms=prior["trim_out_ms"])


def _digest(project_id, path):
    try:
        file = _resolve_input_image(path, {"project_id": project_id, "id": 0})
        if file.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".avif"} and file.stat().st_size:
            return file_sha256(file)
    except (OSError, ValueError, RuntimeError, RunnerUnavailable):
        pass
    return None


def resolve(project_id, shot, style, images, *, check_previous=False):
    version, slots = shot_choices.board(shot["id"], style)
    prev = _previous(project_id, shot) if check_previous or "previous" in slots.get("hang", {}) else None
    available, invalid = {}, []
    for name, slot in slots.items():
        if "previous" in slot:
            image = (dict(path=slot["path"], title=f"前镜出点 · #{prev['job_id']}")
                     if prev and prev == slot["previous"] else None)
        else:
            image = images.get(slot["key"])
        if not image or image["path"] != slot["path"] or _digest(project_id, slot["path"]) != slot["sha256"]:
            invalid.append(name)
            continue
        available["flute_" + name] = image
    return dict(version=version, previous=prev, images=available, invalid=invalid,
                slots={k: v["key"] for k, v in slots.items()})


def view(project_id, shot, style, images):
    info = resolve(project_id, shot, style, images, check_previous=True)
    return dict(**info, names=FLUTE_STATES, stages=flute_stages(style))


def _slot(project_id, key, image, **extra):
    digest = _digest(project_id, image["path"]) if image else None
    if not digest:
        raise HTTPException(422, "请使用本镜可读取的参考图或已通过的关键帧")
    return dict(key=key, path=image["path"], sha256=digest, **extra)


def update(project_id, shot, payload, images, user):
    sid, style = shot["id"], payload.style
    revision, old = shot_choices.board(sid, style)
    if shot["revision"] != payload.revision or revision != payload.version:
        raise HTTPException(409, "分镜或状态图已更新，请刷新后再保存")
    slots = {}
    for name, key in payload.slots.items():
        if name == "hang" and payload.capture:
            continue
        if name == "hang" and key == "previous" and "previous" in old.get(name, {}):
            slots[name] = old[name]
            continue
        if key == "formal":
            raise HTTPException(422, "请选择具体的签字作业")
        slots[name] = _slot(project_id, key, images.get(key))
        if old.get(name, {}).get("key") == key and slots[name] != old[name]:
            raise HTTPException(409, "参考文件已变化，请先解除这个状态的绑定并保存，再重新选择")

    created: Path | None = None
    try:
        if payload.capture:
            prior = _previous(project_id, shot)
            if not prior or prior != payload.previous:
                raise HTTPException(409, "前镜选片、剪点或签字已变化，请刷新")
            opts = ShotExtractFrameIn(apply_to_next_shot=False, expected_revision=prior["revision"],
                                      expected_artifact_version=prior["version"], job_id=prior["job_id"],
                                      offset_ms=max(0, prior["out_ms"] - 1) if prior["out_ms"] else None)
            frame = extract_shot_frame(prior["shot_id"], opts, project_id)
            created = FILES_DIR / frame.frame_path
            slots["hang"] = _slot(project_id, "previous", {"path": frame.frame_path}, previous=prior)
        if len({s["sha256"] for s in slots.values()}) != len(slots):
            raise HTTPException(422, "不同状态需要不同的画面，请检查重复图片")
        with transaction() as conn:
            actor = access.recheck_permission(user["id"], "job:submit")
            access.ensure(actor, project_id, "write")
            current = shots.get(sid)
            if not current or current["revision"] != payload.revision:
                raise HTTPException(409, "镜头已更改")
            if "previous" in slots.get("hang", {}) and slots["hang"]["previous"] != _previous(project_id, current):
                raise HTTPException(409, "前镜已更改，请重新截取")
            if not shot_choices.set_board(conn, sid, style, revision, slots):
                raise HTTPException(409, "状态图已更新，请刷新后再保存")
        created = None
    except ContentOperationError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    finally:
        if created:
            created.unlink(missing_ok=True)
    return view(project_id, shot, style, images)
