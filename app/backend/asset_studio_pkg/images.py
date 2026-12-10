"""asset_studio images 业务域。"""
from __future__ import annotations
from contextlib import ExitStack
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from asset_reference_data import clean_prop_dimensions, image_sha256, record_lineage

from config import FILES_DIR
from db import transaction
from imagetypes import MAX_IMAGE_BYTES, sniff
from paths import resolve_within
from repositories.content import _images_of, assets as asset_repo
from repositories.content import variants as variant_repo
from repositories.jobs import jobs as job_repo
import asset_import_recovery
import jobfiles
import json
import shutil
import sqlite3
import uuid
from log import get_logger
from schemas.assets import AssetImageImportIn, AssetImagePurposeIn
from .policy import IMAGE_CAPABILITY
from .policy import ImportArtifactBad
from .policy import ImportImageRejected
from .policy import ImportUnusable
from .policy import VariantMissing
from .generation import _status_label


_logger = get_logger(__name__)


# ---------- 从成功作业产物导入资产图 ----------

def _prepare_generated_image(asset, payload) -> dict:
    """校验并复制成功图像作业的第 N 个产物，返回待登记的图片意图。

    入参只有 `job_id + artifact_index`，**没有任何路径字段**：文件在哪由服务端
    从作业的产物清单里查。这一步是整个接口里最要紧的边界——
    一旦接受客户端给的路径，"导入一张图"就能变成"删一个服务器文件"。
    """
    job = job_repo.get(payload.job_id)
    if job is None:
        raise ImportUnusable("作业不存在")
    if job["capability"] != IMAGE_CAPABILITY:
        raise ImportUnusable(f"这条作业是{job['capability']}，不是图像生成；"
                             "资产参考图只能从图像作业的产物里存")
    if job["status"] != "succeeded":
        raise ImportUnusable(f"作业现在是「{_status_label(job['status'])}」，"
                             "只有成功结束的图像作业才有可存的产物")

    variant = None
    if payload.variant_id is not None:
        variant = variant_repo.get(payload.variant_id)
        if variant is None:
            raise VariantMissing("形态不存在")
        if variant["asset_id"] != asset["id"]:
            raise ImportUnusable("这个形态不属于这条资产")

    source = jobfiles.artifact_at(job["result_paths_json"], payload.artifact_index)
    # artifact_at 已经确认是边界内的现存文件；后面只取一次大小，不重复 is_file。
    if source is None:
        raise ImportArtifactBad("这个序号在作业产物清单里不存在，或文件已经被清理")

    size = source.stat().st_size
    if size > MAX_IMAGE_BYTES:
        raise ImportImageRejected(f"产物有 {size // 1024 // 1024}MB，"
                                  f"超过参考图上限 {MAX_IMAGE_BYTES // 1024 // 1024}MB")
    with source.open("rb") as fh:
        head = fh.read(16)
    ext = sniff(head)
    if ext is None:
        raise ImportImageRejected("产物不是 PNG / JPEG / WebP，不能当参考图存")

    # 复制而不是移动：作业的产物是生成中心的事实，也是产物审核签字的对象
    # （artifact_version 是按"路径＋存在＋字节数"算的）。搬走它等于偷偷让
    # 已经签过字的产物清单变成空目录，那一签就说不清了。
    target_dir = FILES_DIR / str(asset["id"])
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{ext}"
    copied = target_dir / filename
    rel = f"{asset['id']}/{filename}"
    token = asset_import_recovery.begin(rel, job["id"])

    try:
        shutil.copyfile(source, copied)
        asset_import_recovery.sync_image(copied)
    except OSError as exc:
        _logger.warning("asset_image_copy_failed job=%s error=%s", job["id"], type(exc).__name__)
        asset_import_recovery.discard(token)
        raise
    return {"_import_marker": token, "asset_id": asset["id"],
            "variant_id": variant["id"] if variant is not None else None,
            "source_job_id": job["id"], "path": rel}



def _register_generated_image(prepared: dict) -> dict:
    """只写数据库引用；调用方负责事务与文件补偿。"""
    rel = prepared["path"]
    if prepared["variant_id"] is None:
        row = asset_repo.add_image(prepared["asset_id"], rel)
        if row is None:
            raise ImportUnusable("资产不存在")
    else:
        row = variant_repo.add_image(prepared["variant_id"], rel,
                                    source_job_id=prepared["source_job_id"])
        if row is None:
            raise VariantMissing("形态不存在")
    images = json.loads(row["ref_images"] or "[]")
    return {**prepared, "ref_images": images, "image_count": len(images)}



def import_generated_image(asset, payload) -> dict:
    """兼容已有自行管理事务的调用方，返回未清理的恢复标记。"""
    prepared = _prepare_generated_image(asset, payload)
    try:
        return _register_generated_image(prepared)
    except Exception as exc:
        # 任意登记失败都须撤销已复制的文件／恢复意图，再抛回原错误。
        _logger.warning("asset_image_register_failed error=%s", type(exc).__name__)
        asset_import_recovery.discard(prepared["_import_marker"])
        raise



def remove_variant_image_tx(variant_id: int, path: str) -> tuple[object | None, bool]:
    """在一个事务内从形态摘除图片引用，并在事务后清理盘上文件。"""
    with transaction():
        out, removed = variant_repo.remove_image(variant_id, path)
    if out is not None and removed:
        remove_imported_file(path)
    return out, removed



def _reused_slot_image(asset_id: int, payload: AssetImageImportIn) -> dict | None:
    path = asset_repo.imported_candidate_paths(asset_id, payload.job_id, payload.variant_id or 0).get(
        payload.artifact_index)
    if path is None:
        return None
    if payload.variant_id is None:
        row = asset_repo.get(asset_id)
    else:
        row = variant_repo.get(payload.variant_id)
        if row is not None and row["asset_id"] != asset_id:
            return None
    images = _images_of(row) if row is not None else []
    if row is None or path not in images or json.loads(row["image_purposes"]).get(path) != payload.replace_purpose:
        return None
    existing = resolve_within(FILES_DIR, path)
    if existing is None or not existing.is_file():
        return None
    return {"asset_id": asset_id, "variant_id": payload.variant_id, "source_job_id": payload.job_id,
            "path": path, "ref_images": images, "image_count": len(images)}


def _register_slot_image(prepared: dict, purpose: str, artifact_index: int) -> tuple[dict, list[str]]:
    asset_id, variant_id = prepared["asset_id"], prepared["variant_id"]
    path, job_id = prepared["path"], prepared["source_job_id"]
    if variant_id is None:
        replaced = asset_repo.replace_image_slot(asset_id, path, purpose, prefer_cover=True)
        if replaced is None:
            raise ImportUnusable("资产不存在")
    else:
        replaced = variant_repo.replace_image_slot(variant_id, path, purpose, job_id)
        if replaced is None:
            raise VariantMissing("形态不存在")
    images, stale_paths = replaced
    asset_repo.record_candidate_import(asset_id, job_id, variant_id or 0, artifact_index, path)
    return {**prepared, "ref_images": images, "image_count": len(images)}, stale_paths


def _clean_replaced_images(asset_id: int, paths: list[str]) -> None:
    for path in paths:
        parts = Path(path).parts
        if len(parts) != 2 or parts[0] != str(asset_id) or parts[1] == "..":
            continue
        target = FILES_DIR.joinpath(*parts)
        try:
            if not target.parent.is_symlink() and not target.is_symlink():
                remove_imported_file(path)
        except (OSError, sqlite3.Error) as exc:
            _logger.warning("asset_slot_cleanup_failed asset=%s error=%s", asset_id, type(exc).__name__)


def _maybe_auto_compose_turnaround(asset, variant_id: int | None, purpose: str | None) -> None:
    if asset["kind"] != "character" or purpose not in ("封面定妆", *_SIDE, *_BACK):
        return
    row = asset_repo.get(asset["id"]) if variant_id is None else variant_repo.get(variant_id)
    if row is None:
        return
    refs = set(_images_of(row))
    purposes = json.loads(row["image_purposes"] or "{}")
    active_purposes = {purposes.get(ref) for ref in refs}
    if "三视图" in active_purposes:
        return
    if "封面定妆" not in active_purposes:
        return
    if not any(p in active_purposes for p in _SIDE) or not any(p in active_purposes for p in _BACK):
        return
    from fastapi import HTTPException
    from services.content_operations import ContentOperationError

    try:
        compose_character_turnaround(asset["id"], variant_id=variant_id)
    except (ContentOperationError, HTTPException, OSError, ValueError, sqlite3.Error) as exc:  # pragma: no cover - 拼图失败不影响主图入库
        _logger.warning("auto_compose_turnaround_failed asset_id=%s err=%s", asset["id"], exc)


def import_generated_image_tx(asset, payload: AssetImageImportIn, *,
                              generation_step_id: int | None = None) -> dict:
    """文件准备与补偿均在数据库事务外，持锁协调恢复进程。"""
    from .batches import complete_generation_step

    purpose = payload.replace_purpose
    out = None
    with asset_import_recovery.import_lock():
        if purpose:
            with transaction() as conn:
                reused = _reused_slot_image(asset["id"], payload)
                if reused is not None:
                    complete_generation_step(conn, generation_step_id, reused["path"])
                    out = reused
        if out is None:
            prepared = _prepare_generated_image(asset, payload)
            stale_paths: list[str] = []
            try:
                with transaction() as conn:
                    if purpose:
                        out, stale_paths = _register_slot_image(prepared, purpose, payload.artifact_index)
                    else:
                        out = _register_generated_image(prepared)
                    complete_generation_step(conn, generation_step_id, out["path"])
            except Exception as exc:
                # 任意登记失败都须撤销已复制的文件／恢复意图，再抛回原错误。
                _logger.warning("asset_image_register_failed error=%s", type(exc).__name__)
                asset_import_recovery.discard(prepared["_import_marker"])
                raise
            asset_import_recovery.committed(out.pop("_import_marker"))
            _clean_replaced_images(asset["id"], stale_paths)
    return out



def remove_imported_file(rel_path: str) -> bool:
    """删一张参考图时顺带清文件：只允许清 FILES_DIR 里面的路径。

    `resolve_within` 而不是 `startswith`：后者会把 `data/files` 匹配给
    `data/files-evil`，一条脏记录就能把删除范围带出门外（批次②A 的同一课）。
    """
    target = resolve_within(FILES_DIR, rel_path)
    if target is not None and target.is_file():
        # 只在短写锁内复查引用和清理，避免查到无引用后同时被写入分镜或作业。
        with transaction():
            if asset_repo.image_reference_state(rel_path) is False:
                target.unlink(missing_ok=True)
                return True
    return False


_SIDE = ("侧面90°", "侧面", "侧面细节")
_BACK = ("背面180°", "背面细节", "背面")


def _turnaround_views(asset_id: int, variant_id: int | None) -> list[str]:
    from services.content_operations import ContentOperationError

    row = asset_repo.get(asset_id)
    if row is None:
        raise ContentOperationError(404, "资产不存在")
    if row["kind"] != "character":
        raise ContentOperationError(422, "只有角色资产可以拼三视图")
    if variant_id is not None:
        row = variant_repo.get(variant_id)
        if row is None or row["asset_id"] != asset_id:
            raise ContentOperationError(404, "形态不存在")

    refs = _images_of(row)
    purposes = json.loads(row["image_purposes"] or "{}")
    by_purpose: dict[str | None, str] = {}
    for ref in refs:
        by_purpose.setdefault(purposes.get(ref), ref)
    front = by_purpose.get("封面定妆")
    if not front and refs and purposes.get(refs[0]) not in (*_SIDE, *_BACK, "三视图"):
        front = refs[0]
    side = next((by_purpose[p] for p in _SIDE if p in by_purpose), None)
    back = next((by_purpose[p] for p in _BACK if p in by_purpose), None)
    if not front or not (side or back):
        raise ContentOperationError(422, "请先生成或指定「封面定妆」「侧面90°」「背面180°」中的至少两张视角图再拼版（需含正面）")
    return [ref for ref in (front, side, back) if ref]


def _turnaround_canvas(views: list[str]) -> Image.Image:
    from services.content_operations import ContentOperationError

    canvas = Image.new("RGB", (1536, 864), "white")
    cell_width = canvas.width // len(views)
    with ExitStack() as stack:
        images = []
        for ref in views:
            path = resolve_within(FILES_DIR, ref)
            if path is None or path != FILES_DIR.resolve() / ref:
                raise ContentOperationError(422, "视角图路径无效")
            try:
                source = stack.enter_context(Image.open(path))
                images.append(stack.enter_context(ImageOps.exif_transpose(source).convert("RGBA")))
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise ContentOperationError(422, "视角图文件缺失或无法解码，请重新指定") from exc
        height = min(canvas.height, *(max(1, cell_width * im.height // im.width) for im in images))
        for index, im in enumerate(images):
            width = max(1, min(cell_width, round(im.width * height / im.height)))
            with im.resize((width, height), Image.Resampling.LANCZOS) as scaled:
                x = index * cell_width + (cell_width - width) // 2
                canvas.paste(scaled, (x, (canvas.height - height) // 2), scaled)
    return canvas


def compose_character_turnaround(asset_id: int, *, variant_id: int | None = None,
                                 user_id: int | None = None) -> dict:
    """将同一角色或形态的正、侧、背参考图拼版，追加到其参考图清单。"""
    from services.asset_media import set_image_purpose
    from services.content_operations import ContentOperationError

    views = _turnaround_views(asset_id, variant_id)
    digest = image_sha256(views[0])
    with _turnaround_canvas(views) as canvas:
        def register(conn, rel):
            if not digest or _turnaround_views(asset_id, variant_id) != views or image_sha256(views[0]) != digest:
                raise ContentOperationError(409, "视角图已变更，请重新拼版")
            row = (asset_repo.add_image(asset_id, rel) if variant_id is None
                   else variant_repo.add_image(variant_id, rel))
            set_image_purpose(asset_id, AssetImagePurposeIn(path=rel, purpose="三视图", variant_id=variant_id))
            record_lineage(conn, asset_id, variant_id, rel, views[0], digest)
            return row

        return _save_reference_card(asset_id, variant_id, canvas, register)


def _save_reference_card(asset_id, variant_id, canvas, register):
    from services.content_operations import ContentOperationError

    rel = f"{asset_id}/{uuid.uuid4().hex}.png"
    target = resolve_within(FILES_DIR, rel)
    if target is None or target != FILES_DIR.resolve() / rel:
        raise ContentOperationError(422, "资产图片目录无效")
    target.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        cleanup.callback(target.unlink, missing_ok=True)
        canvas.save(target)
        with transaction() as conn:
            refs = _images_of(register(conn, rel))
        cleanup.pop_all()
    return {"asset_id": asset_id, "variant_id": variant_id, "path": rel,
            "ref_images": refs, "image_count": len(refs)}


def _scale_card_inputs(asset_id):
    from services.content_operations import ContentOperationError

    row = asset_repo.get(asset_id)
    if row is None:
        raise ContentOperationError(404, "资产不存在")
    if row["kind"] != "prop":
        raise ContentOperationError(422, "只有道具资产可以生成尺度卡")
    dimensions = clean_prop_dimensions(json.loads(row["prop_dimensions_json"]))
    if "length_mm" not in dimensions:
        raise ContentOperationError(422, "请先填写道具长度（mm）再生成尺度卡")
    purposes = json.loads(row["image_purposes"])
    refs = [ref for ref in _images_of(row) if purposes.get(ref) != "比例对照"]
    front = next((ref for ref in refs if purposes.get(ref) == "正面全貌"), refs[0] if refs else None)
    return dimensions, front


def generate_prop_scale_card(asset_id: int, *, user_id: int | None = None) -> dict:
    from services.asset_media import set_image_purpose
    from services.content_operations import ContentOperationError

    dimensions, front = _scale_card_inputs(asset_id)
    with Image.new("RGB", (1024, 768), "white") as canvas:
        draw = ImageDraw.Draw(canvas)
        title = ImageFont.load_default(size=32)
        label = ImageFont.load_default(size=22)
        draw.text((48, 24), "Prop scale card", fill="black", font=title)
        values = [str(dimensions.get(key, "?")) for key in ("length_mm", "width_mm", "thickness_mm")]
        draw.text((48, 82), "L x W x T (mm)   " + " x ".join(values), fill="black", font=label)
        status = {True: "Yes", False: "No", None: "Unspecified"}[dimensions.get("is_estimated")]
        draw.text((48, 119), "Estimated: " + status, fill="black", font=label)
        if front:
            path = resolve_within(FILES_DIR, front)
            if path is None or path != FILES_DIR.resolve() / front:
                raise ContentOperationError(422, "道具主图路径无效")
            try:
                with Image.open(path) as original, ImageOps.exif_transpose(original).convert("RGBA") as preview:
                    preview.thumbnail((928, 270), Image.Resampling.LANCZOS)
                    canvas.paste(preview, ((1024 - preview.width) // 2, 156 + (270 - preview.height) // 2), preview)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise ContentOperationError(422, "道具主图缺失或无法解码") from exc

        length = dimensions["length_mm"]
        scale = 920 / max(1700, length)
        for index, (name, mm) in enumerate((("Prop length", length), ("Reference ruler", 100),
                                            ("Adult palm", 180), ("Human height", 1700))):
            y = 445 + index * 76
            draw.text((48, y), f"{name}   {mm} mm", fill="black", font=label)
            end = 48 + round(mm * scale)
            draw.rectangle((48, y + 32, end, y + 39), fill="#324657")
            if name == "Reference ruler":
                for tick in range(0, 101, 10):
                    x = 48 + round(tick * scale)
                    draw.line((x, y + 39, x, y + 47), fill="black")

        def register(conn, rel):
            if _scale_card_inputs(asset_id) != (dimensions, front):
                raise ContentOperationError(409, "道具主图或尺寸已变更，请重新生成")
            row = asset_repo.add_image(asset_id, rel)
            set_image_purpose(asset_id, AssetImagePurposeIn(path=rel, purpose="比例对照"))
            return row

        return _save_reference_card(asset_id, None, canvas, register)
