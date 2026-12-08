"""资产图片上传与删除业务；不依赖 HTTP 上传对象。"""

import fcntl
import json
import os
import re
import sqlite3
import stat
import uuid
from pathlib import Path
from typing import BinaryIO, cast, get_args

import asset_studio
import jobfiles
from config import FILES_DIR
from db import transaction
from imagetypes import ALLOWED_TYPES, MAX_IMAGE_BYTES, is_heic, looks_like
from log import get_logger
from models import AssetImagePurposeIn, AssetInboxSlot, AssetReferenceReplacementIn, AssetOut, VariantOut
from paths import listdir_empty, resolve_within
from repositories.content import ImageSlotDataError, _images_of, assets, shots
from repositories.content import variants as variant_repo
from repositories.jobs import jobs as job_repo
from repositories.reviews import reviews
from repositories.production import production

from .content_operations import ContentOperationError
from .jobs import shot_variant_ids

INBOX_DIR = FILES_DIR.parent / "inbox"
_INBOX_SUFFIXES = "|".join(get_args(AssetInboxSlot))
_INBOX_FILENAME = re.compile(rf"([0-9]+)(?:_({_INBOX_SUFFIXES}))?\.(png|jpe?g|webp)", re.IGNORECASE)
_INBOX_PURPOSES_BY_KIND: dict[str, dict[AssetInboxSlot, str]] = {
    "character": {
        "front": "封面定妆",
        "turnaround": "三视图",
        "closeup": "面部特写",
        "back": "背面细节",
    },
    "scene": {
        "front": "全景定调",
        "turnaround": "机位结构",
        "closeup": "光影时段",
        "back": "材质细节",
    },
    "prop": {
        "front": "正面全貌",
        "turnaround": "比例对照",
        "closeup": "材质细节",
        "back": "展开状态",
    },
}
_INBOX_TYPES = {ext: mime for mime, ext in ALLOWED_TYPES.items()}
_INBOX_TYPES["jpeg"] = "image/jpeg"
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_logger = get_logger(__name__)


def delete_asset(asset_id: int, refs) -> None:
    """删资产并清掉它登记过的图。被镜头引用就不给删。

    不提供 force 旁路：镜头里的悬空 asset_id 比"删不掉"难查得多，
    而且它会在创作中心静默显示成 #12 这种没有名字的东西。
    要删先去创作中心解除引用。
    """
    if refs:
        first = refs[0]
        raise ContentOperationError(
            status_code=409,
            detail=f"这个资产被 {len(refs)} 条镜头引用（如《{first['project_name']}》"
                   f"第 {first['episode_seq']} 集 镜 {first['seq']}），先去创作中心解除引用")
    with transaction():
        # 全量引用复查与删除收进同一事务：即使调用方看不到某些项目的镜头，
        # 也不允许删掉被它们引用的全局资产，且不泄露不可见项目的名称或镜头号。
        all_refs = production.referencing_shot_rows(asset_id)
        if all_refs:
            raise ContentOperationError(
                status_code=409,
                detail="这个资产正被其他项目的镜头引用，无法删除；请联系相关项目解除引用后再试",
            )
        # 先拿到图片清单再删行：删完就取不到了，文件会变成孤儿
        row = assets.get(asset_id)
        if row is None:
            raise ContentOperationError(status_code=404, detail="资产不存在")
        # 清单解析与"删文件只允许删 FILES_DIR 里面"这两件事都已有出处
        # （`_images_of` 认坏 JSON、`remove_imported_file` 走 `resolve_within`）。
        images = _images_of(row)
        assets.delete(asset_id)

    for rel in images:
        asset_studio.remove_imported_file(rel)
    folder = (FILES_DIR / str(asset_id)).resolve()
    if listdir_empty(folder):
        folder.rmdir()


def _read_asset_image(stream: BinaryIO, content_type: str) -> bytes:
    data = stream.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ContentOperationError(status_code=413, detail="图片不能超过 20MB")
    if is_heic(content_type, data[:32]):
        raise ContentOperationError(status_code=415,
                            detail="iPhone 的 HEIC 浏览器显示不了，先转成 JPG 或 PNG 再传")
    if not looks_like(content_type, data[:12]):
        raise ContentOperationError(status_code=415, detail="文件内容和类型对不上")
    return data


def upload_asset_image(asset_id: int, stream: BinaryIO, content_type: str | None) -> AssetOut:
    if content_type is None or content_type not in ALLOWED_TYPES:
        raise ContentOperationError(status_code=415, detail="只收 PNG / JPEG / WebP")
    data = _read_asset_image(stream, content_type)

    # 每个资产一个子目录，文件名用随机串：避免覆盖，也不用处理原始文件名里的怪字符
    target_dir = FILES_DIR / str(asset_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{ALLOWED_TYPES[content_type]}"
    (target_dir / filename).write_bytes(data)

    row = assets.add_image(asset_id, f"{asset_id}/{filename}")
    if row is None:
        # 资产不存在时把刚写的文件删掉，不留垃圾
        (target_dir / filename).unlink(missing_ok=True)
        raise ContentOperationError(status_code=404, detail="资产不存在")
    return AssetOut.from_row(row)


def _inbox_asset(asset_id: int, project_id: int, is_manager: bool) -> sqlite3.Row:
    row = assets.image_target(asset_id)
    if row is None:
        raise ContentOperationError(404, "资产不存在")
    owner = row["project_id"]
    if owner != project_id and not (owner is None and is_manager):
        raise ContentOperationError(403, "无权写入该资产")
    return row


def _cleanup_inbox_image(folder_fd: int, name: str, asset_id: int) -> None:
    try:
        os.unlink(name, dir_fd=folder_fd)
    except FileNotFoundError:
        pass
    except OSError as exc:
        _logger.warning("inbox_image_cleanup_failed asset=%s error=%s", asset_id, type(exc).__name__)


def _store_inbox_image(asset_id: int, project_id: int, is_manager: bool,
                       data: bytes, ext: str, slot: AssetInboxSlot | None) -> tuple[str, str, str | None]:
    folder = FILES_DIR / str(asset_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    relative_path = f"{asset_id}/{name}"
    stale_paths: list[str] = []
    purpose: str | None = None
    folder_fd = os.open(folder, _DIRECTORY_FLAGS)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        output_fd = os.open(name, flags, 0o644, dir_fd=folder_fd)
        committed = False
        try:
            with os.fdopen(output_fd, "wb") as output:
                output.write(data)
            with transaction():
                # 资产归属可能在文件准备期间变更，登记前持写锁复查。
                asset = _inbox_asset(asset_id, project_id, is_manager)
                purpose_map = _INBOX_PURPOSES_BY_KIND.get(asset["kind"], _INBOX_PURPOSES_BY_KIND["character"])
                purpose = purpose_map.get(slot) if slot is not None else None
                if purpose:
                    replaced = assets.replace_image_slot(asset_id, relative_path, purpose)
                    if replaced is None:
                        raise ContentOperationError(404, "资产不存在")
                    _, stale_paths = replaced
                elif not assets.append_image(asset_id, relative_path):
                    raise ContentOperationError(404, "资产不存在")
            committed = True
        finally:
            if not committed:
                _cleanup_inbox_image(folder_fd, name, asset_id)
        for old_path in stale_paths:
            parts = Path(old_path).parts
            if len(parts) == 2 and parts[0] == str(asset_id) and parts[1] != "..":
                try:
                    with transaction():
                        if assets.image_reference_state(old_path) is False:
                            _cleanup_inbox_image(folder_fd, parts[1], asset_id)
                except (OSError, sqlite3.Error) as exc:
                    _logger.warning("inbox_image_cleanup_failed asset=%s error=%s", asset_id, type(exc).__name__)
    finally:
        os.close(folder_fd)
    return relative_path, asset["name"], purpose


def _same_inbox_file(inbox_fd: int, filename: str, original: os.stat_result) -> bool:
    current = os.stat(filename, dir_fd=inbox_fd, follow_symlinks=False)
    return (os.path.samestat(original, current) and original.st_size == current.st_size
            and original.st_mtime_ns == current.st_mtime_ns)


def _import_inbox_file(inbox_fd: int, filename: str, asset_id: int, slot: AssetInboxSlot | None,
                       content_type: str, project_id: int, is_manager: bool) -> tuple[dict, str | None]:
    _inbox_asset(asset_id, project_id, is_manager)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(filename, flags, dir_fd=inbox_fd), "rb") as source:
        original = os.fstat(source.fileno())
        if not stat.S_ISREG(original.st_mode):
            raise ContentOperationError(415, "只收普通图片文件")
        try:
            # 文件锁持有到源文件清理结束，避免并发扫描重复登记。
            fcntl.flock(source.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ContentOperationError(409, "文件正在入库，请稍后再扫描") from None
        data = _read_asset_image(source, content_type)
        if not _same_inbox_file(inbox_fd, filename, original):
            raise ContentOperationError(409, "文件已变化，请保存完整后再扫描")
        path, asset_name, purpose = _store_inbox_image(asset_id, project_id, is_manager, data,
                                                       ALLOWED_TYPES[content_type], slot)
        item = {"asset_id": asset_id, "asset_name": asset_name, "slot": slot, "purpose": purpose, "path": path}
        try:
            if not _same_inbox_file(inbox_fd, filename, original):
                return item, "已入库，收件箱中的文件已变化，仍保留"
            os.unlink(filename, dir_fd=inbox_fd)
        except FileNotFoundError:
            pass
        except OSError:
            return item, "已入库，源文件清理失败，请先移出收件箱再扫描"
        return item, None


def import_inbox_images(project_id: int, user_id: int, is_manager: bool) -> dict:
    try:
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        inbox_fd = os.open(INBOX_DIR, _DIRECTORY_FLAGS)
    except OSError as exc:
        raise ContentOperationError(500, "无法打开 Codex 收件箱，请检查目录权限") from exc

    imported = []
    skipped = []
    try:
        try:
            with os.scandir(inbox_fd) as entries:
                files = sorted((entry for entry in entries if not entry.name.startswith(".")
                                and not entry.is_dir(follow_symlinks=False)), key=lambda entry: entry.name)
        except OSError as exc:
            raise ContentOperationError(500, "无法读取 Codex 收件箱，请检查目录权限") from exc
        for file in files:
            filename = file.name
            match = _INBOX_FILENAME.fullmatch(filename)
            reason = None
            if not match:
                reason = "文件名不符合收件箱命名规则"
            else:
                asset_id = int(match[1])
                slot = cast(AssetInboxSlot, match[2].lower()) if match[2] else None
                try:
                    if asset_id > 2**63 - 1:
                        reason = "资产不存在"
                    elif not file.is_file(follow_symlinks=False):
                        reason = "只收普通图片文件"
                    else:
                        item, reason = _import_inbox_file(inbox_fd, filename, asset_id, slot,
                                                          _INBOX_TYPES[match[3].lower()], project_id, is_manager)
                        imported.append(item)
                except ContentOperationError as exc:
                    reason = exc.detail
                except ImageSlotDataError as exc:
                    reason = f"{exc}，源文件仍保留"
                except (OSError, sqlite3.Error) as exc:
                    _logger.warning("inbox_image_failed user=%s project=%s asset=%s error=%s",
                                    user_id, project_id, match[1], type(exc).__name__)
                    reason = "图片入库失败，源文件仍保留"
            if reason:
                skipped.append({"file": filename.encode("utf-8", "replace").decode(), "reason": reason})
    finally:
        os.close(inbox_fd)
    return {"inbox_dir": str(INBOX_DIR), "imported": imported, "skipped": skipped}


def delete_asset_image(asset_id: int, path: str) -> AssetOut:
    with transaction():
        row, removed = assets.remove_image(asset_id, path)
    if row is None:
        raise ContentOperationError(status_code=404, detail="资产不存在")
    if not removed:
        raise ContentOperationError(status_code=404, detail="这张图不在该资产下")

    # 只删 FILES_DIR 里的文件：path 来自调用方，拼完解析后必须仍在上传目录内
    asset_studio.remove_imported_file(path)
    return AssetOut.from_row(row)


def delete_variant(variant_id: int) -> None:
    images = asset_studio.delete_variant(variant_id)
    # 文件在库提交之后再清：事务里只做库内写（db.transaction 的边界），
    # 反过来"文件没了、记录还在"会在画廊里留下一张打不开的图
    for rel in images:
        asset_studio.remove_imported_file(rel)


def upload_variant_image(variant_id: int, asset_id: int, stream: BinaryIO, content_type: str | None) -> VariantOut:
    """为某个资产形态上传一张本地参考图，复用资产图片安全校验并写入所属资产目录。"""
    data = stream.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ContentOperationError(
            status_code=413,
            detail=f"图片大小超过上限 {MAX_IMAGE_BYTES // 1024 // 1024}MB",
        )
    ctype = (content_type or "").lower()
    if is_heic(ctype, data[:32]):
        raise ContentOperationError(status_code=422, detail="暂不支持 HEIC/HEIF，请先转为 PNG/JPG/WebP")
    if ctype not in ALLOWED_TYPES:
        raise ContentOperationError(status_code=422, detail="仅支持 PNG、JPG、WebP 图片")
    if not looks_like(ctype, data[:32]):
        raise ContentOperationError(status_code=422, detail="文件内容与声明的图片格式不符")
    target_dir = FILES_DIR / str(asset_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{ALLOWED_TYPES[ctype]}"
    target = target_dir / filename
    target.write_bytes(data)
    rel = f"{asset_id}/{filename}"
    updated = variant_repo.add_image(variant_id, rel, source_job_id=None)
    if updated is None:
        raise ContentOperationError(status_code=404, detail="形态不存在")
    return VariantOut.from_row(updated)


def delete_variant_image(variant_id: int, path: str) -> VariantOut:
    """从某个形态的图清单里摘掉一张，并清掉它在 `FILES_DIR` 里的那个文件。

    这一条是本轮补上的**出口**：0033 有 `VariantRepository.remove_image`，
    但没有任何接口能调它——结果形态的图只能进不能出，导错一张就得删整个形态
    （连带把别的图也清了）。基础参考图从来都有删除入口，两边不对称就是缺一条路。

    边界与资产删图同一条：`path` 来自调用方，但只有**已经登记在这个形态下**的路径
    才摘得掉（`remove_image` 判），落盘删除再走 `resolve_within(FILES_DIR, …)`，
    所以这里既删不掉别人的图，也删不掉目录外的文件。
    """
    out, removed = asset_studio.remove_variant_image_tx(variant_id, path)
    if out is None:
        raise asset_studio.VariantMissing("形态不存在")
    if not removed:
        # 与"删资产的参考图"同一条口径：路径不在这一份清单里就回 404，
        # 不能回一句"删好了"而实际什么都没动——那是最难查的一种假成功。
        raise ContentOperationError(status_code=404, detail="这张图不在该形态下")
    return VariantOut.from_row(out)


def set_image_purpose(asset_id: int, payload: AssetImagePurposeIn) -> None:
    variant_id = payload.variant_id
    with transaction() as conn:
        row = assets.get(asset_id) if variant_id is None else variant_repo.get(variant_id)
        if (row is None or (variant_id is not None and row["asset_id"] != asset_id)
                or payload.path not in _images_of(row)):
            raise ContentOperationError(status_code=404, detail="这张图不在指定的资产或形态下")
        purposes = json.loads(row["image_purposes"])
        purpose = payload.purpose.strip()
        if purpose:
            purposes[payload.path] = purpose
        else:
            purposes.pop(payload.path, None)
        if variant_id is None:
            conn.execute("UPDATE asset SET image_purposes = ? WHERE id = ?",
                         (json.dumps(purposes, ensure_ascii=False), asset_id))
        else:
            conn.execute("UPDATE asset_variant SET image_purposes = ? WHERE id = ?",
                         (json.dumps(purposes, ensure_ascii=False), variant_id))

_FRAME_KEYS = {"first_frame_image": "image", "last_frame_image": "last_frame_image"}


def _asset_frame_path(value: str, asset_id: int) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    for prefix in ("/api/files/", "/files/", "files/"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    path = Path(value)
    if path.is_absolute():
        parent = next((root for root in (FILES_DIR.absolute(), FILES_DIR.resolve()) if path.is_relative_to(root)), None)
        if parent is None:
            return None
        path = path.relative_to(parent)
    if len(path.parts) != 2 or path.parts[0] != str(asset_id) or path.name == "..":
        return None
    return path.as_posix()


def _reference_uses(project_id: int, asset_id: int) -> list[dict]:
    uses = []
    for row in job_repo.video_reference_receipts(project_id):
        receipt = json.loads(row["resources_json"])
        for field, key in _FRAME_KEYS.items():
            path = _asset_frame_path(receipt.get(key, ""), asset_id)
            if path:
                current = row[field] or ""
                replaceable = not current or _asset_frame_path(current, asset_id) == path
                uses.append({**{name: row[name] for name in ("job_id", "shot_id", "seq",
                                                            "episode_id", "episode_seq")},
                             "path": path, "field": field, "current": current if replaceable else "",
                             "replaceable": replaceable})
    return uses


def asset_reference_usage(project_id: int, asset_id: int) -> list[dict]:
    uses = _reference_uses(project_id, asset_id)
    signs = reviews.signs_by_targets("job", {row["job_id"] for row in uses})
    available = {path for path in {row["path"] for row in uses}
                 if (target := resolve_within(FILES_DIR, path)) is not None and target.is_file()}
    return [{**row, "image_available": row["path"] in available,
             "signed": any(sign["decision"] == "approved"
                                 for sign in signs.get(row["job_id"], []))}
            for row in uses]


def replace_asset_references(project_id: int, asset_id: int,
                             payload: AssetReferenceReplacementIn) -> int:
    if _asset_frame_path(payload.old_path, asset_id) != payload.old_path:
        raise ContentOperationError(422, "旧图路径不属于这条资产")
    if payload.new_path == payload.old_path:
        raise ContentOperationError(422, "请选择另一张图")
    with transaction():
        asset = assets.get(asset_id)
        if asset is None or asset["project_id"] not in (None, project_id):
            raise ContentOperationError(404, "资产不存在")
        registered = set(_images_of(asset))
        for variant in variant_repo.list_by_asset(asset_id):
            registered.update(_images_of(variant))
        target = resolve_within(FILES_DIR, payload.new_path)
        if (target is None or not target.is_file()
                or _asset_frame_path(payload.new_path, asset_id) != payload.new_path):
            raise ContentOperationError(422, "替换图必须属于这条资产且仍可读取")
        uses = _reference_uses(project_id, asset_id)
        prior_frames = {(row["shot_id"], row["field"]) for row in uses if row["path"] == payload.new_path}
        eligible = {(row["shot_id"], row["field"], row["current"])
                    for row in uses
                    if row["path"] == payload.old_path and row["replaceable"]}
        changes: dict[int, dict[str, str]] = {}
        for change in payload.changes:
            if (change.shot_id, change.field, change.expected) not in eligible:
                raise ContentOperationError(409, "镜头帧输入已变化，请刷新影响清单后重试")
            if payload.new_path not in registered and (change.shot_id, change.field) not in prior_frames:
                raise ContentOperationError(422, "已换下的历史图只能恢复到用过该图的帧位置")
            changes.setdefault(change.shot_id, {})[change.field] = payload.new_path
        for shot_id, fields in changes.items():
            shots.set_frame_image(shot_id, **fields)
        return len(changes)


def character_appearances(project_id: int, asset_id: int) -> list[dict]:
    rows = production.recent_character_appearances(project_id, asset_id, limit=8)
    variant_rows = {row["id"]: row for row in variant_repo.list_by_asset(asset_id)}
    items = []
    for row in rows:
        names = [variant_rows[vid]["name"] for vid in sorted(shot_variant_ids(row)) if vid in variant_rows]
        index = next((i for i, art in enumerate(jobfiles.artifacts(row["result_paths_json"]))
                      if art["exists"] and Path(art["path"]).suffix.lower() in {".mp4", ".webm", ".mov", ".m4v"}), None)
        items.append({**{key: row[key] for key in ("shot_id", "seq", "summary", "episode_id",
                                                "episode_seq", "job_id", "finished_at")},
                      "variant_names": names, "artifact_index": index})
    return items
