"""SDXL side profiles shared by training candidates and paired, offline A/B plans."""
from __future__ import annotations

import re
from typing import Literal

from PIL import Image, ImageDraw, ImageChops

import config
import managed_storage as fs
from . import training_images as images
from .local_render import add_node, weight_id as model_id

Mode = Literal['none', 'openpose', 'depth', 'combined']
WEIGHT = 'xinsir-union-sdxl-promax.safetensors'
SIZE = (576, 768)
# Union type must be explicit. Values are (strength, end of conditioning).
PRESETS = {'none': {}, 'openpose': {'openpose': (.95, .85)}, 'depth': {'depth': (.8, .85)},
           'combined': {'openpose': (.75, .8), 'depth': (.6, .85)}}

# COCO-18 OpenPose order, in a 352 x 470 frame. Screen direction comes from
# the visible ear/eye/nose, not the subject's anatomical left or right.
KEYPOINTS = {
    'left': [(149, 71), (177, 100), (167, 113), (161, 183), (155, 252),
             (188, 115), (190, 184), (175, 260), (167, 218), (163, 329),
             (172, 435), (185, 218), (178, 330), (182, 439), None, (157, 61), None, (180, 66)],
    'right': [(208, 73), (175, 101), (161, 116), (149, 192), (139, 263),
              (190, 114), (222, 182), (251, 241), (162, 220), (132, 329),
              (91, 435), (191, 219), (214, 324), (239, 437), (199, 62), None, (178, 68), None],
}
LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10),
         (1, 11), (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17)]
COLORS = ['ff0000', 'ff5500', 'ffaa00', 'ffff00', 'aaff00', '55ff00', '00ff00', '00ff55', '00ffaa',
          '00ffff', '00aaff', '0055ff', '0000ff', '5500ff', 'aa00ff', 'ff00ff', 'ff00aa', 'ff0055']


def skeleton(side):
    if side not in KEYPOINTS:
        raise ValueError('骨架只支持朝画面左或右的全身侧姿')
    points = [(round(p[0]*SIZE[0]/352), round(p[1]*SIZE[1]/470)) if p else None for p in KEYPOINTS[side]]
    canvas = Image.new('RGB', SIZE)
    draw = ImageDraw.Draw(canvas)
    for color, (a, b) in zip(COLORS, LIMBS):
        source, target = points[a], points[b]
        if source and target:
            draw.line([source, target], fill=tuple(round(x*.6) for x in bytes.fromhex(color)), width=10)
    for color, p in zip(COLORS, points):
        if p:
            x, y = p
            draw.ellipse((x-5, y-5, x+5, y+5), fill='#'+color)
    return canvas


def depth_map(stream):
    image = images.decode(stream, remaining=8_000_000, png_only=True)
    if image.width * 4 != image.height * 3:
        raise ValueError('深度图需为竖向 3:4，不能拉伸或截断人物')
    r, g, b = image.split()
    low, high = r.getextrema()
    if ImageChops.difference(r, g).getbbox() or ImageChops.difference(r, b).getbbox() or high - low < 32:
        raise ValueError('请提供近白远黑、有层次的灰度深度图，不能使用彩色原图或空图')
    return image.resize(SIZE, Image.Resampling.BILINEAR)


def weight_id():
    return model_id('controlnet', WEIGHT, '姿态')


def availability():
    try:
        weight_id()
    except (ValueError, OSError, RuntimeError):
        return dict(weight=WEIGHT, present=False)
    return dict(weight=WEIGHT, present=True)


def snapshot(mode, side, depth=None):
    if side not in KEYPOINTS or mode not in PRESETS or mode == 'none':
        raise ValueError('姿态控制仅适用于左、右全身侧身缺口')
    preset = PRESETS[mode]
    if ('depth' in preset) != bool(depth):
        raise ValueError('深度控制需要单独提供一张同方向的深度图')
    result = dict(mode=mode, weight=WEIGHT, identity=weight_id(),
                  settings={k: list(v) for k, v in preset.items()})
    if depth:
        result['depth'] = depth
    if 'openpose' in preset:
        result['skeleton'] = images.image_digest(skeleton(side))
    return result


def apply(workflow, mode, inputs):
    """Attach the control chain in a fixed order without dropping the negative branch."""
    preset = PRESETS[mode]
    if not preset or set(inputs) != set(preset):
        raise ValueError('姿态模式和控制图不匹配')
    sampler = workflow['6']['inputs']
    positive, negative = sampler['positive'], sampler['negative']

    def add(kind, **kwargs):
        return add_node(workflow, kind, **kwargs)

    model = add('ControlNetLoader', control_net_name=WEIGHT)
    for name, (strength, end) in preset.items():
        control = add('SetUnionControlNetType', control_net=model, type=name)
        image = add('LoadImage', image=inputs[name])
        positive = add('ControlNetApplyAdvanced', positive=positive, negative=negative, control_net=control,
                       image=image, strength=strength, start_percent=0.0, end_percent=end, vae=['1', 2])
        negative = [positive[0], 1]
    sampler.update(positive=positive, negative=negative)


def verified_maps(aid, side, control, depth_ref):
    depth = control.get('depth')
    if snapshot(control['mode'], side, depth) != control:
        raise ValueError('姿态控制模型、参数或骨架已变更，请退回后重新提交')
    result = {}
    if 'skeleton' in control:
        result['openpose'] = skeleton(side)
    if depth:
        result['depth'] = verified_depth(aid, depth_ref, depth)
    return result


def verified_depth(aid, depth_ref, depth):
    if not depth_ref or not re.fullmatch(rf'{aid}/training-[0-9a-f]{{32}}\.png', depth_ref):
        raise ValueError('深度图不属于该角色')
    with fs.locked(config.FILES_DIR, depth_ref, exclusive=False) as (_, stream, verify):
        image = depth_map(stream)
        if images.image_digest(image) != depth:
            raise ValueError('深度图已变化，请退回后重新提交')
        verify()
    return image
