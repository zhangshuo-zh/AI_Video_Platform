"""Trusted identity inputs and their lineage, kept separate from pose, captions and latent images."""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import managed_storage as fs
from repositories import training_storage as store
from repositories.jobs import jobs
from . import identity_control as ip, local_render, lora_training as train


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    mode: Literal['soft', 'portrait', 'face', 'light']
    portrait: str = Field(min_length=3, max_length=512)
    detail: str | None = Field(default=None, min_length=3, max_length=512)
    lora_job_id: int | None = Field(default=None, gt=0, le=2**63-1, strict=True)

    lora_step: int = Field(default=0, ge=0, le=4999, strict=True)

    def sources(self):
        if self.detail == self.portrait:
            raise ValueError('头部和腰部请分别选择两张独立参考')
        return [self.portrait] + ([self.detail] if self.detail else [])


def _weight(name):
    group = 'clip_vision' if name == ip.VISION else 'ipadapter'
    return local_render.weight_id(group, name, '身份参考')


def availability(project, asset):
    files = {}
    for role, name in [('vision', ip.VISION), ('portrait', ip.PLUS), ('face', ip.FACE)]:
        try:
            _weight(name)
            present = True
        except (ValueError, OSError, RuntimeError):
            present = False
        files[role] = dict(name=name, present=present)
    releases = store.released_adapters(project, asset, train.PROVIDER)
    return dict(files=files, adapters=[dict(id=r['id'], base=r['base'], name=r['name'], step=r['checkpoint_step']) for r in releases])


def release(project, aid, base, job_id, step=0):
    match = next((r for r in store.released_adapters(project, aid, train.PROVIDER)
                  if r['id'] == job_id and r['base'] == base and r['checkpoint_step'] == step), None)
    if not match:
        raise ValueError('只能使用本项目、同角色和同底模的正式 LoRA')
    job = jobs.get(job_id)
    if not job:
        raise ValueError('角色训练作业已失效')
    frozen = json.loads(job['params_json'])
    plan = train.Plan.model_validate(frozen['plan'])
    name = train.adapter_name(plan, job_id, match['digest'], step)
    if (name != match['name'] or fs.identity(train._base(base).resolve()) != frozen['base']
            or train.validate(fs.checked(train.runtime()[3], name)) != match['digest']):
        raise ValueError('已登记的 LoRA 或底模已变化，请重新核验')
    parents: set[str] = set()
    if train.frames(project, plan, origins=parents) != frozen['hashes']:
        raise ValueError('LoRA 的训练图片已变化，请重新核验')
    return dict(job_id=job_id, name=name, digest=match['digest'], parents=sorted(parents))


def snapshot(project, aid, base, choice):
    choice.sources()
    roles = ip.settings(choice.mode, bool(choice.detail))
    required = {ip.VISION} | {name for name, _ in roles.values()}
    weights = {name: _weight(name) for name in sorted(required)}
    lora = release(project, aid, base, choice.lora_job_id, choice.lora_step) if choice.lora_job_id else None
    return dict(selection=choice.model_dump(exclude=set() if choice.lora_step else {'lora_step'}), weights=weights, lora=lora,
                regions={role: list(ip.REGIONS[role]) for role in roles},
                strengths={role: roles[role][1] for role in roles}, window=list(ip.WINDOW))


def verified(project, aid, base, identity, references):
    choice = Selection.model_validate(identity['selection'])
    if snapshot(project, aid, base, choice) != identity:
        raise ValueError('身份权重或区域参数已变化，请退回后重新提交')
    inputs = {}
    for key, ref in [('portrait', choice.portrait), ('detail', choice.detail)]:
        if ref:
            if ref not in references:
                raise ValueError('身份参考未绑定到本次训练选图')
            image = references[ref]
            inputs[key] = image
    return inputs
