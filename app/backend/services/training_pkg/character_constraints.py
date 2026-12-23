"""Keep identity, screen orientation and the wearer's mounting side independent."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import identity_control, sample_slots
from .local_render import add_node

Phrase = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[\w .'-]+$")]
Side = Literal['left', 'right']


class Attributes(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    trigger: str = Field(min_length=1, max_length=48, pattern=r'^[\w-]+$')
    face: Phrase
    hair: Phrase
    garment: Phrase
    crown: Phrase
    sword: Phrase
    hip: Side
    focus: bool = Field(default=False, strict=True)


def near_hip(side):
    """In a true profile the near hip is the subject's left when looking screen-left."""
    if side not in ('left', 'right'):
        raise ValueError('属性约束仅支持左、右全身侧身')
    return side


def snapshot(attributes, side):
    near = near_hip(side) == attributes.hip
    opposite = 'right' if side == 'left' else 'left'
    target = sample_slots.target(side)['prompt']
    mount = 'on the visible hip' if near else 'on the far hip behind the body'
    positive = ', '.join([
        attributes.trigger, 'solo', 'one person', target, f'looking {side}', attributes.face,
        f'({attributes.hair}:1.20)', attributes.crown, f'({attributes.garment}:1.20)',
        'empty hands', f'one sheathed sword {mount} attached to belt', attributes.sword,
        'shoes visible', 'plain gray background', '3d',
    ])
    negative = (f'blurry, low quality, multiple people, twins, multiple views, split screen, character sheet, '
                f'front view, looking at viewer, facing {opposite}, duplicate swords, holding sword, unsheathed blade')
    focus = None
    if attributes.focus:
        if not near:
            raise ValueError('佩剑位于远侧，不能在可见侧强化挂点')
        focus = dict(region=[100 if side == 'right' else 236, 256, 240, 384, 40], strength=1.25,
                     text=f'(single sheathed sword:1.30), ({attributes.sword}:1.35), metal crossguard, suspended from waist belt')
    return dict(version=1, focus=focus, attributes=attributes.model_dump(), side=side, near=near,
                positive=positive, negative=negative)


def apply(graph, frozen, side):
    if frozen != snapshot(Attributes.model_validate(frozen['attributes']), side):
        raise ValueError('属性、佩剑挂点或朝向已变更，请重新生成')
    graph['3']['inputs']['text'] = frozen['positive']
    graph['4']['inputs']['text'] = frozen['negative']

    focus = frozen['focus']
    if not focus:
        return
    sampler = graph['6']['inputs']
    if sampler['positive'] != ['3', 0]:
        raise ValueError('佩剑区域约束需要先于姿态控制应用')

    def add(kind, **kwargs):
        return add_node(graph, kind, **kwargs)

    mask = identity_control.feathered_region(add, focus['region'])
    words = add('CLIPTextEncode', clip=graph['3']['inputs']['clip'], text=focus['text'])
    region = add('ConditioningSetMask', conditioning=words, mask=mask, strength=focus['strength'],
                 set_cond_area='default')
    sampler['positive'] = add('ConditioningCombine', conditioning_1=sampler['positive'], conditioning_2=region)
