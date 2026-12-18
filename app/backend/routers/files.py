"""按项目或资产的读取权限提供上传的音频、镜头截帧和定妆图。"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from access import ensure, ensure_asset
from config import FILES_DIR
from deps import require_user
from image_previews import thumbnail_response
from paths import resolve_uploaded_audio, resolve_within
from services.audio import AUDIO_MIME_TYPES

router = APIRouter(prefix="/files", tags=["files"])
_IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}


@router.get("/{rel:path}")
def get_file(rel: str, request: Request, thumb: bool = False, user=Depends(require_user)) -> Response:
    parts = rel.split("/")
    missing = HTTPException(status_code=404, detail="文件不存在")
    if len(parts) < 2 or any(p in ("", ".", "..") for p in parts) or "\\" in rel or "\x00" in rel:
        raise missing
    scoped = parts[0] in ("audio", "shots")
    if scoped and (len(parts) < 3 or (parts[0] == "audio" and len(parts) != 3)):
        raise missing
    owner_id = parts[1] if scoped else parts[0]
    if not owner_id.isascii() or not owner_id.isdecimal() or len(owner_id) > 19 or int(owner_id) >= 2**63:
        raise missing
    if scoped:
        ensure(user, int(owner_id), "read")
    else:
        ensure_asset(int(owner_id), user, "read")

    types = AUDIO_MIME_TYPES if parts[0] == "audio" else _IMAGE_TYPES
    media = types.get(Path(parts[-1]).suffix.lstrip(".").lower())
    if media is None:
        raise missing
    try:
        target = resolve_uploaded_audio(int(owner_id), rel) if parts[0] == "audio" else resolve_within(FILES_DIR, rel)
        # 真实文件必须仍是刚刚鉴权的那条路径，包括中间项目目录。
        if target is None or target != FILES_DIR.resolve() / rel or not target.is_file():
            raise missing
    except (OSError, RuntimeError):
        raise missing from None
    if thumb and media in _IMAGE_TYPES.values():
        return thumbnail_response(target, request)
    return FileResponse(target, media_type=media, headers={"Cache-Control": "no-store"})
