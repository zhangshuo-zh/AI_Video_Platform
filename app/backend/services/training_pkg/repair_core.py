"""Pixel-space selection, optional reference alignment and masked SDXL refinement."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from . import local_render, prop_geometry, prop_layers, prop_parts, repair_evidence, training_images
from .prop_geometry import Points

SIZE = 640
CURRENT = "@current"
TARGETS = {
    'crown': ('发冠', 'small carved green jade hair crown around the topknot, horizontal gold hairpin'),
    'pendant': ('腰饰', 'single small ornate metal waist pendant hanging from the belt, long silk tassel'),
    'sword': ('佩剑', 'sheathed straight sword hanging from a belt, jade hilt, brass guard, black scabbard'),
    'other': ('其他细节', 'detailed costume accessory'),
}

class Guide(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ref: str = Field(min_length=3, max_length=512)
    points: Points
    lock: bool = Field(default=False, strict=True)
    angle: int = Field(default=0, ge=-180, le=180, strict=True)


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    proof: str = Field(pattern='^[a-f0-9]{64}$')
    target: Literal['crown', 'pendant', 'sword', 'other']
    points: Points
    guide: Guide | None = None
    perspective: prop_geometry.Perspective | None = None
    part: prop_parts.Binding | None = None
    foreground: prop_layers.Foreground | None = None
    preserve: list[Points] = Field(default_factory=list, max_length=6)
    seam: bool = Field(default=False, strict=True)
    prompt: str = Field(default='', max_length=512)
    denoise: float = Field(default=.45, ge=.12, le=.85, strict=True)
    seed: int = Field(default=42, ge=0, le=2**31-1, strict=True)


def selection(size, points, *, local=True):
    """Two opposite corners or a traced polygon. Coordinates use original image pixels."""
    width, height = size
    if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
        raise ValueError('选区超出原图边界，请重新框选')
    xs, ys = zip(*points)
    left, top = min(xs), min(ys)
    w, h = max(xs) - left + 1, max(ys) - top + 1
    if min(w, h) < 6 or max(w, h) > 2048:
        raise ValueError('选区宽高应在 6 到 2048 像素之间')
    if local and (w*h*4 > width*height or max(w, h) > min(size)):
        raise ValueError('一次只修一个局部，选区外框不超过全图四分之一，长边不超过原图短边')
    mask = Image.new('L', (w, h), 255 if len(points) == 2 else 0)
    if len(points) > 2:
        ImageDraw.Draw(mask).polygon([(x-left, y-top) for x, y in points], fill=255)
        if mask.histogram()[255] < max(36, w*h//50):
            raise ValueError('描边面积过小，请沿道具边缘圈选')
    return (left, top, left+w, top+h), mask


def context(size, bounds):
    x0, y0, x1, y1 = bounds
    side = min(min(size), max(96, round(max(x1-x0, y1-y0)*1.6)))
    x = max(0, min(size[0]-side, (x0+x1-side)//2))
    y = max(0, min(size[1]-side, (y0+y1-side)//2))
    return x, y, x+side, y+side


def region(size, edit, original=None, *, layers=None):
    bounds, mask = selection(size, edit.points)
    covered = prop_geometry.exclude(mask, bounds, size, edit.preserve)
    if edit.foreground:
        if original is None or original.size != size:
            raise ValueError('分层保护需要读取待修原图')
        extracted = prop_layers.protect(original, bounds, mask, edit.foreground)
        if layers is not None:
            layers.update(extracted)
        covered += sum(prop_layers.counts(extracted).values())
    if edit.perspective and (not edit.guide or edit.guide.angle != 0):
        raise ValueError('透视贴合需要参考图，请将额外旋转设为零')
    if edit.seam and not edit.perspective:
        raise ValueError('接缝补底需要透视贴合')
    return bounds, mask, covered


def _aligned(image, edit, target_size, *, antialias=False):
    guide = edit.guide
    target, _ = selection(target_size, edit.points)
    size = (target[2]-target[0], target[3]-target[1])
    bounds, mask = selection(image.size, guide.points, local=False)
    piece = image.crop(bounds).convert('RGBA')
    piece.putalpha(mask)
    if edit.perspective:
        return prop_geometry.project(piece, edit.perspective, bounds, target, image.size, target_size,
                                     antialias=antialias)
    if guide.angle:
        piece = piece.rotate(-guide.angle, resample=Image.Resampling.BICUBIC, expand=True)
        piece = piece.crop(piece.getbbox())
    return piece.resize(size, Image.Resampling.LANCZOS)


def _core(piece, mask):
    # Erode within BOTH outlines. SDXL can refine the seam but cannot repaint this interior.
    alpha = ImageChops.multiply(piece.getchannel('A'), mask)
    radius = max(1, min(4, min(mask.size)//18))
    safe = ImageOps.expand(alpha, radius, fill=0).filter(ImageFilter.MinFilter(radius*2+1))
    safe = safe.crop((radius, radius, mask.width+radius, mask.height+radius))
    protected = safe.point(lambda p: 255 if p >= 224 else 0)
    if not protected.getbbox():
        raise ValueError('参考图和目标交叠范围太小，请调整选区或取消保留细节')
    return protected


def _locked(edit, reference, mask, size):
    if reference is None or not edit.guide:
        raise ValueError('缺少需要保留的参考细节')
    piece = _aligned(reference, edit, size)
    protected = _core(piece, mask)
    if edit.perspective:
        piece = _aligned(reference, edit, size, antialias=True)
    return piece.convert('RGB'), protected


def prepare(original, edit, reference=None, *, evidence=None):
    """Only the crop and its mask go to the local engine. Reference pixels are a starting hint."""
    layers: dict[str, Image.Image] = {}
    bounds, mask, covered = region(original.size, edit, original, layers=layers)
    frame = context(original.size, bounds)
    if evidence is not None:
        evidence.update(covered=covered)
        if layers:
            evidence.update(layers=prop_layers.counts(layers),
                            foreground=training_images.jpeg(prop_layers.preview(original, bounds, frame, layers)))
    offset = bounds[0]-frame[0], bounds[1]-frame[1]
    crop = original.crop(frame).convert('RGB')
    matte = Image.new('L', crop.size)
    matte.paste(mask, offset)
    if edit.guide:
        if reference is None:
            raise ValueError('需要提供已核验的道具参考')
        piece = _aligned(reference, edit, original.size)
        if edit.seam:
            prop_geometry.extend_edges(crop, offset, mask, piece)
        crop.paste(piece, offset, ImageChops.multiply(piece.getchannel('A'), mask))
        if edit.guide.lock:
            protected = _core(piece, mask)
            matte.paste(0, offset, protected)
            if evidence is not None and edit.part:
                evidence["locked"] = protected.histogram()[255]
    return resize_inputs(crop, matte)


def resize_inputs(crop, matte):
    """Encode both polygon and disconnected masks at the model's native resolution."""
    crop.info.clear()
    matte.info.clear()
    return (crop.resize((SIZE, SIZE), Image.Resampling.LANCZOS),
            matte.resize((SIZE, SIZE), Image.Resampling.NEAREST).convert('RGB'))


def graph(edit, base, adapter=None, *, source='__UPLOADED_IMAGE__', mask='__CONTROL_repair__'):
    text = edit.prompt or TARGETS[edit.target][1]
    plan = SimpleNamespace(base=base, resolution=SIZE, seed=edit.seed,
                           samples=[SimpleNamespace(caption=text + ', intricate details, consistent light, 3d render')])
    flow = local_render.graph(plan, adapter)
    local_render.use_reference(flow, source, edit.denoise)
    matte = local_render.add_node(flow, 'LoadImage', image=mask)
    region = local_render.add_node(flow, 'ImageToMask', image=matte, channel='red')
    latent = local_render.add_node(flow, 'SetLatentNoiseMask', samples=['5', 0], mask=region)
    flow['6']['inputs']['latent_image'] = latent
    return flow


def merge(original, edit, patch, reference=None):
    """Discard the entire VAE round-trip outside the selection, including the feather fringe."""
    bounds, mask, _ = region(original.size, edit, original)
    result = merge_mask(original, bounds, mask, patch)
    if edit.guide and edit.guide.lock:
        detail, protected = _locked(edit, reference, mask, original.size)
        result.paste(detail, bounds[:2], protected)
    return result


def merge_mask(original, bounds, mask, patch):
    if patch.size != (SIZE, SIZE):
        raise ValueError('局部重绘返回画布尺寸错误')
    x, y, right, bottom = context(original.size, bounds)
    area = patch.resize((right-x, bottom-y), Image.Resampling.LANCZOS)
    part = area.crop((bounds[0]-x, bounds[1]-y, bounds[2]-x, bounds[3]-y))
    radius = min(6, max(1, min(mask.size)*.045))
    expanded = Image.new('L', (mask.width+40, mask.height+40))
    expanded.paste(mask, (20, 20))
    feather = expanded.filter(ImageFilter.GaussianBlur(radius)).crop((20, 20, 20+mask.width, 20+mask.height))
    result = original.copy()
    result.paste(part, bounds[:2], ImageChops.multiply(feather, mask))
    result.info.clear()
    return result


def compare(original, result, edit, reference=None):
    if original.size != result.size or result.mode != 'RGB' or original.mode != 'RGB':
        raise ValueError('修复前后尺寸或颜色模式不一致')
    if training_images.image_digest(original) != edit.proof:
        raise ValueError('待修图已变化，请刷新')
    layers: dict[str, Image.Image] = {}
    bounds, mask, covered = region(original.size, edit, original, layers=layers)
    delta = ImageChops.difference(original, result)
    if not delta.getbbox():
        raise ValueError('选区内没有像素变化')
    area = delta.crop(bounds)
    delta.paste((0, 0, 0), bounds[:2], mask)
    if delta.getbbox():
        raise ValueError('选区外存在改动，不能采用')
    locked = 0
    if edit.guide and edit.guide.lock:
        detail, protected = _locked(edit, reference, mask, original.size)
        diff = ImageChops.difference(result.crop(bounds), detail)
        if Image.composite(diff, Image.new('RGB', mask.size), protected).getbbox():
            raise ValueError('参考细节锁定区域发生变化，不能采用')
        locked = protected.histogram()[255]
    changed = repair_evidence.channel_max(area)
    return dict(**({"layers": prop_layers.counts(layers)} if layers else {}), **({"covered": covered} if covered else {}), bounds=list(bounds), context=list(context(original.size, bounds)), size=list(original.size),
                changed=mask.width*mask.height-changed.histogram()[0], selected=mask.histogram()[255], outside=0, locked=locked)
