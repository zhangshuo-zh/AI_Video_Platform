"""Cache bounded image previews, after the caller has checked access to the source."""

from functools import lru_cache
import hashlib
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException, Request, Response
from PIL import Image, ImageOps

_PREVIEW_SIZE = (320, 320)
_MAX_SOURCE_PIXELS = 40_000_000
_FORMATS = ["PNG", "JPEG", "WEBP"]


def preview_candidate(path: Path) -> bool:
    """只检查图头与尺寸，解码和缩放仍由缩略图请求完成。"""
    try:
        with Image.open(path, formats=_FORMATS) as image:
            return image.width * image.height <= _MAX_SOURCE_PIXELS
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


@lru_cache(maxsize=128)
def _webp(path: Path, version: tuple[int, ...]) -> bytes:
    with Image.open(path, formats=_FORMATS) as image:
        if image.width * image.height > _MAX_SOURCE_PIXELS:
            raise HTTPException(422, "原图尺寸超出缩略图处理范围")
        image.draft("RGB", _PREVIEW_SIZE)
        image.thumbnail(_PREVIEW_SIZE)
        thumb = ImageOps.exif_transpose(image)
        thumb = thumb.convert("RGBA" if "A" in thumb.getbands() or "transparency" in thumb.info else "RGB")
        with BytesIO() as out:
            thumb.save(out, "WEBP", quality=78)
            return out.getvalue()


def thumbnail_response(path: Path, request: Request) -> Response:
    try:
        stat = path.stat()
        version = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        etag = '"' + hashlib.sha256(repr((path, version, _PREVIEW_SIZE)).encode()).hexdigest() + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        validators = request.headers.get("if-none-match", "").split(",")
        if any(candidate.strip().removeprefix("W/") in (etag, "*") for candidate in validators):
            return Response(status_code=304, headers=headers)
        return Response(_webp(path, version), media_type="image/webp", headers=headers)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(404, "缩略图不可用，可查看原图") from exc

def preview_cache(*, clear=False):
    if clear:
        _webp.cache_clear()
    info = _webp.cache_info()
    return dict(count=info.currsize, limit=info.maxsize)
