"""Route appearance to the model branch, independently of SDXL depth/pose conditioning."""
from __future__ import annotations

from . import pose_control
from .local_render import add_node

VISION = 'clip_vision_h.safetensors'
PLUS = 'ip-adapter-plus_sdxl_vit-h.safetensors'
FACE = 'ip-adapter-plus-face_sdxl_vit-h.safetensors'
# Rectangles in the full-body 576 x 768 training canvas. Feather the internal edges.
REGIONS = {'portrait': (96, 0, 384, 264, 64), 'detail': (80, 240, 416, 400, 72)}
HEAD = {'light': .25, 'soft': .25, 'portrait': .65, 'face': .65, 'global': .65}
WINDOW = (.05, .85)


def settings(mode, detail):
    """The job snapshot and the actual graph must use identical weights."""
    if mode not in HEAD or mode == 'global' and detail:
        raise ValueError('身份参考模式和图片不一致')
    result = {'portrait': (FACE if mode == 'face' else PLUS, HEAD[mode])}
    if detail:
        result['detail'] = (PLUS, .25 if mode == 'light' else .60)
    return result


def feathered_region(add, region):
    x, y, width, height, falloff = region
    canvas = add('SolidMask', value=0.0, width=pose_control.SIZE[0], height=pose_control.SIZE[1])
    region = add('SolidMask', value=1.0, width=width, height=height)
    region = add('FeatherMask', mask=region, left=falloff, top=falloff if y else 0,
                 right=falloff, bottom=falloff)
    return add('MaskComposite', destination=canvas, source=region, x=x, y=y, operation='add')


def apply(workflow, mode, inputs):
    """Attach references after LoRA. Global is an unmasked experimental control."""
    if set(inputs) not in ({'portrait'}, {'portrait', 'detail'}):
        raise ValueError('身份参考模式和图片不一致')
    roles = settings(mode, 'detail' in inputs)
    sampler = workflow['6']['inputs']
    if workflow['5']['class_type'] != 'EmptyLatentImage':
        raise ValueError('身份参考不能同时用作图生图初始画面')
    workflow['5']['inputs'].update(width=pose_control.SIZE[0], height=pose_control.SIZE[1])

    def add(kind, **kwargs):
        return add_node(workflow, kind, **kwargs)

    model = sampler['model']
    encoder = add('CLIPVisionLoader', clip_name=VISION)
    adapters = {}
    for role, (weight, strength) in roles.items():
        if weight not in adapters:
            adapters[weight] = add('IPAdapterModelLoader', ipadapter_file=weight)
        image = add('LoadImage', image=inputs[role])
        image = add('PrepImageForClipVision', image=image, interpolation='LANCZOS',
                    crop_position='pad', sharpening=0.0)
        options = {} if mode == 'global' else {'attn_mask': feathered_region(add, REGIONS[role])}
        model = add('IPAdapterAdvanced', model=model, clip_vision=encoder, ipadapter=adapters[weight],
                    image=image, weight=strength, start_at=WINDOW[0], end_at=WINDOW[1],
                    weight_type='linear', combine_embeds='concat', embeds_scaling='V only', **options)
    sampler['model'] = model
