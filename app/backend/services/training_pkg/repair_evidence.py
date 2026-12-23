"""Read-only pixel evidence for local edits. The mask grants permission, not approval."""
from PIL import Image, ImageChops, ImageStat

from . import training_images as images


def channel_max(delta):
    """Treat even the smallest single-channel difference as one changed pixel."""
    red, green, blue = delta.split()
    return ImageChops.lighter(red, ImageChops.lighter(green, blue))


def compare(before: Image.Image, after: Image.Image, mask: Image.Image) -> dict:
    if before.mode != 'RGB' or after.mode != 'RGB' or mask.mode != 'L':
        raise ValueError('修复前后需要 RGB 图，蒙版需要灰度图')
    if before.size != after.size or before.size != mask.size:
        raise ValueError('修复前后和蒙版的画幅必须一致，不能裁剪或缩放')
    counts = mask.histogram()
    if sum(counts[1:255]):
        raise ValueError('蒙版只能使用纯白和纯黑，不要羽化')
    selected = counts[255]
    # Use actual pixels, not the bounding rectangle. Disconnected parts and holes matter.
    box = mask.getbbox()
    if box is None or 4 * selected > mask.width * mask.height:
        raise ValueError('白色可改区域不能为空，也不能超过全图四分之一')

    delta = ImageChops.difference(before, after)
    peak = channel_max(delta)
    total = sum(peak.histogram()[1:])
    inside = sum(peak.histogram(mask)[1:])
    outside = total - inside
    mae = sum(ImageStat.Stat(delta, mask).mean) / 3
    del peak, delta  # Release the large intermediates before hashing the RGB buffers.
    return dict(
        before_proof=images.image_digest(before), after_proof=images.image_digest(after),
        mask_proof=images.image_digest(mask), width=mask.width, height=mask.height,
        box=list(box), mask_pixels=selected, changed=total, inside_changed=inside,
        outside_changed=outside, inside_mae=round(mae, 8),
        status='leak' if outside else 'review' if inside else 'unchanged',
    )


def review(before, after, mask):
    """Normalize EXIF orientation before comparing. Never smooth or threshold mask edges."""
    def decode(stream, png_only=False):
        return images.decode(stream, remaining=16_000_000, png_only=png_only, pixel_exact=True)

    matte = decode(mask, png_only=True)
    red, green, blue = matte.split()
    if ImageChops.difference(red, green).getbbox() or ImageChops.difference(red, blue).getbbox():
        raise ValueError('请上传黑白蒙版，白色允许修改，黑色保护原图')
    del matte, green, blue
    return compare(decode(before), decode(after), red)
