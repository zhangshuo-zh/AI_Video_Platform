"""Shared image and loopback-only visual inference helpers for dataset and output review."""
import base64
import hashlib
import json
import time
from io import BytesIO

from PIL import Image, ImageChops, ImageStat, ImageOps, UnidentifiedImageError

from services import vision_ollama as vision
from services.asset_vision_transport import _VisionError


def thumbnail(path, size):
    with Image.open(path) as image:
        return image.convert('RGB').resize((size, size), Image.Resampling.LANCZOS)


def distance(a, b):
    """Mean absolute RGB difference on equal-size thumbnails, in 0..255."""
    return round(sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3, 2)


def jpeg(source):
    buf = BytesIO()
    if isinstance(source, Image.Image):
        image = source.copy()
    else:
        with Image.open(source) as original:
            image = original.convert('RGB')
    image.thumbnail((768, 768))
    image.convert('RGB').save(buf, 'JPEG', quality=92)
    return base64.b64encode(buf.getvalue()).decode()


def recognize(address: tuple[str, str], images, instruction, fields, deadline):
    schema = dict(type='object', additionalProperties=False, required=list(fields),
                  properties={k: dict(type='string', enum=list(options)) for k, options in fields.items()})
    with vision.vision_slot():
        answer = vision.ollama_vision_chat(address[0], address[1], images, instruction, deadline, schema=schema)
    parsed = json.loads(answer)
    if (not isinstance(parsed, dict) or set(parsed) != set(fields)
            or any(not isinstance(v, str) or v not in fields[k] for k, v in parsed.items())):
        raise ValueError('视觉模型返回的维度不完整')
    return parsed


def resolve(key):
    try:
        return vision.checked_local_vision(key, time.monotonic() + 10)
    except _VisionError as exc:
        raise ValueError('本机视觉模型不可用或已变化，请刷新后重选') from exc


def image_digest(image):
    return hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest()


def decode(stream, *, remaining=300000000, png_only=False, pixel_exact=False):
    limit = 32 * 1024**2
    content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError('单图不能超过 32 MiB')
    try:
        with Image.open(BytesIO(content)) as im:
            if png_only and im.format != 'PNG':
                raise ValueError('仅支持静态 PNG')
            if pixel_exact and im.width * im.height > remaining:
                raise ValueError(f'逐像素对照单图最多 {remaining:,} 像素')
            if (min(im.size) < 256 or max(im.size) > 8192 or im.width * im.height > remaining
                    or im.format not in ('PNG', 'WEBP', 'JPEG') or getattr(im, 'is_animated', False)):
                raise ValueError('需要 256 至 8192 像素的静态 PNG、JPEG 或 WebP' + ('' if pixel_exact else '，总计最多 3 亿像素'))
            if pixel_exact:
                # Pillow reduces 16-bit PNGs to 8-bit RGB, which can hide real edits.
                if im.format == 'PNG' and content[24] > 8:  # IHDR sample depth
                    raise ValueError('逐像素对照请先导出 8 位 PNG')
                if im.has_transparency_data:
                    alpha = im.convert('RGBA').getchannel('A')
                    if alpha.histogram()[255] < im.width * im.height:
                        raise ValueError('逐像素对照需要不透明的图片和蒙版')
            return ImageOps.exif_transpose(im).convert('RGB')
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError('训练图片无法安全解码') from exc
