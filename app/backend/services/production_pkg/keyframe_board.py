"""整张图板先解码切片，后在同一个写事务中复核设计、镜号和版本。"""
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

import access
from config import FILES_DIR
from db import transaction
from imagetypes import MAX_IMAGE_BYTES
from media_upload import save_upload
from repositories.content import episodes, shots
from schemas.keyframe_board import BoardImport, KeyframeGuide
from shot_frame_store import publish_frame

_MAX_PIXELS = 24_000_000
_decode_slots = BoundedSemaphore(2)


def current_guide(episode_id: int) -> dict:
    episode = episodes.get(episode_id)
    if episode is None:
        raise HTTPException(404, "创作单元不存在")
    return json.loads(episode["keyframe_guide"]) or {"version": 0, "targets": []}


def _check_targets(episode_id: int, plan: KeyframeGuide) -> None:
    if current_guide(episode_id)["version"] != plan.version:
        raise HTTPException(409, "本集关键帧设计已更新，请重新打开核对")
    rows = shots.get_many([target.shot_id for target in plan.targets])
    for target in plan.targets:
        shot = rows.get(target.shot_id)
        if (not shot or shot["episode_id"] != episode_id or shot["seq"] != target.seq
                or shot["revision"] != target.expected_revision):
            raise HTTPException(409, f"第 {target.seq} 镜发生变化，请重新打开核对")
        if isinstance(plan, BoardImport) and shot["first_frame_image"] and not target.replace:
            raise HTTPException(409, f"第 {target.seq} 镜已有首帧，请确认替换或取消勾选")


def _validate_write(episode_id: int, plan: KeyframeGuide, project_id: int, user_id: int) -> None:
    actor = access.recheck_permission(user_id, "doc:write")
    project = access.ensure_by("episode", episode_id, actor, "write", "创作单元")
    if project["id"] != project_id:
        raise HTTPException(409, "项目发生变化，请刷新后重试")
    _check_targets(episode_id, plan)


def _save(episode_id: int, plan: KeyframeGuide, revisions: dict[int, int]) -> dict:
    guide = plan.model_dump(exclude={"width", "height"})
    guide["version"] += 1
    for target in guide["targets"]:
        target["replace"] = False
        if target["shot_id"] in revisions:
            target["expected_revision"] = revisions[target["shot_id"]]
    episodes.set_keyframe_guide(episode_id, guide)
    return guide


def save_guide(episode_id: int, plan: KeyframeGuide, project_id: int, user_id: int) -> dict:
    with transaction():
        _validate_write(episode_id, plan, project_id, user_id)
        return _save(episode_id, plan, {})


def _slice_board(file: UploadFile, plan: BoardImport, directory: Path) -> dict[int, Path]:
    source = directory / "board"
    save_upload(file, source, MAX_IMAGE_BYTES, "请选择非空且不超过 20 MB 的图板")
    try:
        with Image.open(source, formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > _MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise HTTPException(422, "请选择不超过 2400 万像素的静态图片")
            ImageOps.exif_transpose(image, in_place=True)
            if image.size != (plan.width, plan.height):
                raise HTTPException(422, "图板尺寸与预览不符，请重新选择")
            board = image.convert("RGBA" if image.has_transparency_data else "RGB")
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(422, "无法解码图板，请使用有效的 PNG、JPEG 或 WebP") from exc
    paths = {}
    with board:
        # 固定所有格子的尺寸，末尾不足一行或一列的余数不分配给最后一格。
        w, h = board.width // plan.columns, board.height // plan.rows
        top = plan.inset_y if plan.inset_y is not None else plan.inset
        if w - 2 * plan.inset < 32 or h - 2 * top < 32:
            raise HTTPException(422, "每格裁切后至少需要 32 × 32 像素，请减少内缩或调整网格")
        for target in plan.targets:
            row, col = divmod(target.cell, plan.columns)
            box = (col * w + plan.inset, row * h + top,
                   (col + 1) * w - plan.inset, (row + 1) * h - top)
            path = directory / f"{target.cell}.png"
            with board.crop(box) as tile:
                tile.save(path, format="PNG")
            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise HTTPException(413, "单格 PNG 超过 20 MB，请降低图板分辨率")
            paths[target.cell] = path
    return paths


def import_board(episode_id: int, plan: BoardImport, file: UploadFile,
                 project_id: int, user_id: int) -> dict:
    _check_targets(episode_id, plan)
    with TemporaryDirectory(dir=FILES_DIR, prefix=".board-") as tmp, ExitStack() as rollback:
        if not _decode_slots.acquire(blocking=False):
            raise HTTPException(429, "正在切分其他图板，请稍后重试")
        try:
            paths = _slice_board(file, plan, Path(tmp))
        finally:
            _decode_slots.release()
        revisions = {}
        frames = []
        with transaction():
            _validate_write(episode_id, plan, project_id, user_id)
            for target in plan.targets:
                path = publish_frame(paths[target.cell], project_id, rollback)
                shot = shots.set_frame_image(target.shot_id, first_frame_image=path)
                if shot is None:
                    raise HTTPException(409, "镜头发生变化，已取消本次写入")
                revisions[target.shot_id] = shot["revision"]
                frames.append({"shot_id": target.shot_id, "seq": target.seq,
                               "first_frame_image": path, "revision": shot["revision"]})
            saved = _save(episode_id, plan, revisions)
        rollback.pop_all()
    return {"version": saved["version"], "frames": frames}
