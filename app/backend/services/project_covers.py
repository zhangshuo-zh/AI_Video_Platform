"""项目封面只引用当前项目的本地帧或资产图片，原件仍归原模块管理。"""
import json
from pathlib import Path
import sqlite3

from fastapi import HTTPException

import access
import config
from db import transaction
from image_previews import preview_candidate
from paths import resolve_within
from repositories.projects import projects
from schemas.projects import ProjectCover, ProjectCoverIn, ProjectCoverOption


def _sources(ids: list[int], assets: bool) -> dict[int, dict[str, str]]:
    by_id: dict[int, dict[str, str]] = {pid: {} for pid in ids}
    for row in projects.cover_sources(ids, assets=assets):
        pid = row["project_id"]
        if "episode" in row.keys():
            prefix = f"shots/{pid}/"
            title = f"第 {row['episode']} 集 · 第 {row['seq']} 镜"
            images = [(row["first_frame_image"], title + "首帧"), (row["last_frame_image"], title + "尾帧")]
        else:
            prefix = f"{row['id']}/"
            try:
                refs = json.loads(row["ref_images"])
            except (TypeError, ValueError):
                continue
            if not isinstance(refs, list):
                continue
            kind = {"scene": "场景", "character": "角色", "prop": "道具"}.get(row["kind"], "资产")
            images = [(ref, f"{kind} · {row['name']} · {n}") for n, ref in enumerate(refs, 1)]
        for raw, label in images:
            if not isinstance(raw, str):
                continue
            path = raw.removeprefix("/files/")
            if (not path.startswith(prefix) or len(path) > 1024
                    or any(c in path for c in ("\\", "?", "#", "\x00"))
                    or any(s in ("", ".", "..") for s in path.split("/"))
                    or Path(path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}):
                continue
            by_id[pid].setdefault(path, label)
    return by_id


def _exists(path: str) -> bool:
    try:
        file = resolve_within(config.FILES_DIR, path)
        return bool(file and file == config.FILES_DIR.resolve() / path and file.is_file() and preview_candidate(file))
    except (OSError, RuntimeError, ValueError):
        return False


def resolve_project_covers(rows: list[sqlite3.Row], assets: bool) -> dict[int, ProjectCover]:
    by_id = _sources([r["id"] for r in rows], assets)
    covers = {}
    for row in rows:
        pid = row["id"]
        choices = by_id[pid]
        saved = row["cover_path"]
        pinned = bool(saved and saved in choices and _exists(saved))
        path = saved if pinned else next((p for p in choices if _exists(p)), "")
        covers[pid] = ProjectCover(path=path, label=choices.get(path, ""), pinned=pinned,
                                   missing=bool(saved and not pinned), revision=row["cover_revision"])
    return covers


def project_cover_options(pid: int, assets: bool) -> list[ProjectCoverOption]:
    return [ProjectCoverOption(path=p, label=label) for p, label in _sources([pid], assets)[pid].items()
            if _exists(p)]


def set_project_cover(user, pid: int, payload: ProjectCoverIn, assets: bool) -> None:
    access.ensure(user, pid, "write")
    if payload.path and (payload.path not in _sources([pid], assets)[pid] or not _exists(payload.path)):
        raise HTTPException(422, "请选用本项目仍可读取的分镜或资产图片")
    with transaction():
        actor = access.recheck_permission(user["id"], "project:write")
        project = access.ensure(actor, pid, "write")
        if project["status"] != "active":
            raise HTTPException(409, "请先恢复项目再修改封面")
        if payload.path and not payload.path.startswith("shots/"):
            access.recheck_permission(user["id"], "asset:read")
        if payload.path and payload.path not in _sources([pid], assets)[pid]:
            raise HTTPException(409, "图片已移除，请重新选择")
        if not projects.set_cover(pid, payload.path, payload.expected_revision):
            raise HTTPException(409, "封面已被修改，请刷新后重新选择")
