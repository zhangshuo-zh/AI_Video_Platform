"""Offline profile experiments use verified checkpoints, never production registration."""
import json
import re
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import character_constraints as constraints, identity_control, local_render, lora_training, pose_control

ARMS = ('plain', 'split', 'depth', 'head', 'dual')


class Recipe(BaseModel):
    model_config = ConfigDict(extra='forbid')
    attributes: constraints.Attributes
    side: constraints.Side
    seed: int = Field(ge=0, le=2147483647, strict=True)
    mode: Literal['depth', 'head', 'dual'] = 'head'


def workflow(base, adapter, attributes, seed, side, mode, plain=''):
    if mode not in ARMS or not re.fullmatch(r'[\w.-]+\.safetensors', adapter or ''):
        raise ValueError('仅接受有效对照组和 LoRA 文件名')
    frozen = constraints.snapshot(attributes, side)
    plan = SimpleNamespace(base=base, seed=seed, resolution=pose_control.SIZE[1],
                           samples=[SimpleNamespace(caption=plain)])
    graph = local_render.graph(plan, adapter)
    graph['5']['inputs']['width'] = pose_control.SIZE[0]
    if mode != 'plain':
        constraints.apply(graph, frozen, side)
    if mode in ('depth', 'head', 'dual'):
        pose_control.apply(graph, 'depth', {'depth': f'depth-{side}.png'})
    if mode in ('head', 'dual'):
        refs = {'portrait': 'portrait.png'}
        if mode == 'dual':
            refs['detail'] = 'waist.png'
        identity_control.apply(graph, 'light', refs)
    return graph


def export(project, jid, step, recipe):
    job, _, digest = lora_training.candidate(project, jid, step)
    plan = lora_training.Plan.model_validate(json.loads(job['params_json'])['plan'])
    alias = f'profile-{jid}-{step or plan.steps}-{digest[:12]}.safetensors'
    graph = workflow(plan.base, alias, recipe.attributes, recipe.seed, recipe.side, recipe.mode)
    return dict(workflow=graph, sha256=digest, adapter=alias, step=step or plan.steps,
                inputs=[node['inputs']['image'] for node in graph.values() if node['class_type'] == 'LoadImage'])
