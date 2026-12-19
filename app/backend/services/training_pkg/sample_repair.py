"""Versioned local repairs for pending samples. A repair never approves a training sample."""
from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from typing import ContextManager, Literal

from pydantic import BaseModel, ConfigDict, Field

import config
import jobfiles
import managed_storage as fs
from db import transaction
from repositories import training_props, training_supplements as repo
from repositories.jobs import jobs
from . import identity_refs, prop_sources, local_render, lora_training as train, prop_parts, prop_fit, prop_geometry, repair_core as core
from . import sample_fill as fill, sample_review as review, training_images as images


class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ticket: str = Field(pattern='^[a-f0-9]{32}$')
    action: Literal['adopt', 'discard']
    proof: str = Field(pattern='^[a-f0-9]{64}$')
    after: str | None = Field(default=None, pattern='^[a-f0-9]{64}$')
    checked: set[Literal['detail', 'outside']] = Field(default_factory=set)
    note: str = Field(default='', max_length=300)


def _part_source(project, row, part):
    return prop_parts.resolve(training_props.catalog(project, row['asset_id']), row, part)


def _version(c, row, edit):
    if edit.part:
        training_props.active(c, row['asset_id'], edit.part.template, edit.part.version)


def _inputs(project, row, edit, *, locating=False):
    _, original = review.verified(project, row, edit.proof)
    if edit.part:
        source = _part_source(project, row, edit.part)
        placed = prop_parts.placement(source, edit.points, edit.part.component, edit.part.span)
        if (edit.guide != core.Guide.model_validate(placed['guide']) or
                edit.perspective != placed['perspective'] or edit.target != placed['target']):
            raise ValueError('修复与已登记的部件模板不一致，请重新定位')
    if not locating:
        core.selection(original.size, edit.points)
    parents: set[str] = set()
    if not edit.guide:
        return original, None, parents
    ref = edit.guide.ref
    if ref == core.CURRENT:
        core.selection(original.size, edit.guide.points, local=False)
        return original, original, parents
    guide = prop_sources.read(project, row, ref, parents)
    if not locating:
        core.selection(guide.size, edit.guide.points, local=False)
    return original, guide, parents


def _preview(original, guide, edit):
    evidence: dict = {}
    crop, matte = core.prepare(original, edit, guide, evidence=evidence)
    return dict(preview=images.jpeg(crop), mask=images.jpeg(matte), **evidence)


def preview(project, key, edit):
    original, guide, _ = _inputs(project, review.pending(project, key), edit)
    return _preview(original, guide, edit)


def change_template(project, key, actor, body):
    row = review.pending(project, key)
    if bool(body.template) != bool(body.version) or (not body.template and not body.name):
        raise ValueError('请填写模板名称，修改时请携带模板版本')
    value = None
    if body.action == 'save':
        src = body.source
        if not src or src.ref == core.CURRENT or (src.outline and len(src.outline) < 3):
            raise ValueError('请选择独立原图，轮廓至少需三点')
        edit = core.Edit(proof=body.proof, target='sword', points=src.corners,
                         guide=core.Guide(ref=src.ref, points=src.outline or src.corners))
        _, guide, _ = _inputs(project, row, edit, locating=True)
        prop_geometry.validate_quad(src.corners, guide.size)
        bounds, _ = core.selection(guide.size, src.corners, local=False)
        if src.outline:
            core.selection(guide.size, src.outline, local=False)
            if any(not(bounds[0]-1<=x<=bounds[2] and bounds[1]-1<=y<=bounds[3]) for x,y in src.outline):
                raise ValueError('参考轮廓须位于四角外框内')
        value = dict(source=src.model_dump(mode='json'), proof=images.image_digest(guide))
    elif not body.template or body.source:
        raise ValueError('请指定待移除的旧部件')
    else:
        review.verified(project, row, body.proof)
    with transaction() as c:
        fill.authorize(project, actor)
        repo.require_pending(c, row)
        return training_props.change(c, row['asset_id'], actor, body, value)


def locate(project, key, body):
    row = review.pending(project, key)
    if body.mode == 'part':
        if not body.part or body.perspective or body.preserve:
            raise ValueError('请选择已登记部件，清除旧定位后重试')
        part = body.part
        source = _part_source(project, row, part)
        placed = prop_parts.placement(source, body.points, part.component, part.span)
        edit = core.Edit(proof=body.proof, points=body.points, part=part, foreground=body.foreground,
                         prompt=body.prompt, denoise=body.denoise, seed=body.seed, seam=body.seam, **placed)
        original, guide, _ = _inputs(project, row, edit)
        return dict(edit=edit.model_dump(mode='json'), measure={}, notes=[prop_parts.LABELS[part.component]+'已贴合，请核对遮挡和接缝。'],
                    **_preview(original, guide, edit))
    if body.part:
        raise ValueError('请使用部件模板贴合')
    original, guide, _ = _inputs(project, row, body, locating=True)
    edit, measure, notes = prop_fit.propose(original, guide, body)
    return dict(edit=edit.model_dump(mode='json'), measure=measure, notes=notes, **_preview(original, guide, edit))


def _engine(project, row):
    spec = row['spec']
    adapter = (spec.get('identity') or {}).get('lora')
    if adapter and identity_refs.release(project, row['asset_id'], spec['base'], adapter['job_id']) != adapter:
        raise ValueError('正式角色权重已变更')
    return dict(base=fs.identity(train._base(spec['base']).resolve()), adapter=adapter)


def enqueue(project, key, actor, edit):
    row = review.pending(project, key)
    original, guide, _ = _inputs(project, row, edit)
    core.prepare(original, edit, guide)
    local_render.endpoint()
    draft = dict(ticket=uuid.uuid4().hex, edit=edit.model_dump(mode='json'), **_engine(project, row))
    params = dict(key=key, asset=row['asset_id'], repair=draft)
    with transaction() as c:
        fill.authorize(project, actor, submit=True)
        _version(c, row, edit)
        jid = jobs.create(dict(project_id=project, execution_mode='local', capability='image', kind='image',
                               provider_code=fill.PROVIDER, model_code=row['spec']['base'], params=params,
                               created_by=actor, source_version=draft['ticket'],
                               prompt_snapshot='局部重绘 · ' + core.TARGETS[edit.target][0]))['id']
        repo.update_repair(c, row, dict(row['spec'], repair=dict(draft, job=jid)))
    return dict(job=jid)


def _evidence(row, original, result, edit, guide):
    stats = core.compare(original, result, edit, guide)
    proof = images.image_digest(result)
    if proof in row['spec']['blocked']:
        raise ValueError('修复与已有图、留出或历史版本重复')
    return proof, stats


def generate(job, folder, run):
    project = job['project_id']
    fill.authorize(project, job['created_by'], submit=True)
    params = json.loads(job['params_json'])
    row = review.pending(project, params['key'], repairing=True)
    draft = params['repair']
    if row['asset_id'] != params['asset'] or row['spec'].get('repair') != dict(draft, job=job['id']):
        raise ValueError('局部重绘作业已失效')
    if any(draft[k] != value for k, value in _engine(project, row).items()):
        raise ValueError('底模或正式权重已变化')
    edit = core.Edit.model_validate(draft['edit'])
    original, guide, _ = _inputs(project, row, edit)
    crop, matte = core.prepare(original, edit, guide)
    init, mask = folder/'repair-source.png', folder/'control-repair.png'
    crop.save(init)
    matte.save(mask)
    flow = core.graph(edit, row['spec']['base'], (draft['adapter'] or {}).get('name'))
    raw = local_render.render(run, folder, 'patch', local_render.endpoint(), flow, init=init, controls={'repair': mask})
    with raw.open('rb') as stream:
        result = core.merge(original, edit, images.decode(stream, remaining=core.SIZE**2), guide)
    proof, stats = _evidence(row, original, result, edit, guide)
    output = folder/'sample.png'
    result.save(output)
    return output, proof, stats


def import_result(project, key, actor, payload, stream):
    try:
        edit = core.Edit.model_validate_json(payload)
    except ValueError as exc:
        raise ValueError('局部修复参数格式错误') from exc
    row = review.pending(project, key)
    original, guide, _ = _inputs(project, row, edit)
    if edit.perspective:
        # Validate the source and target even if the imported image has no locked core.
        core.prepare(original, edit, guide)
    result = images.decode(stream, png_only=True, remaining=original.width*original.height)
    proof, stats = _evidence(row, original, result, edit, guide)
    with fill.store_png(row['asset_id'], result) as ref, transaction() as c:
        fill.authorize(project, actor)
        _version(c, row, edit)
        draft = dict(ticket=uuid.uuid4().hex, ref=ref, edit=edit.model_dump(mode='json'), proof=proof, stats=stats)
        repo.update_repair(c, row, dict(row['spec'], repair=draft))
    return dict(ticket=draft['ticket'])


def decide(project, key, actor, body):
    row = review.pending(project, key, repairing=True)
    spec = dict(row['spec'])
    draft = spec.pop('repair', None)
    if not draft or draft['ticket'] != body.ticket or body.proof != draft['edit']['proof']:
        raise ValueError('当前修复已变化，请刷新对照')
    if row['repair_status'] in review.ACTIVE:
        raise ValueError('局部重绘还在运行，请等待或取消作业')
    change = dict(draft, action=body.action, before_ref=row['ref'], actor=actor, note=body.note,
                  checked=sorted(body.checked))
    adopt = body.action == 'adopt'
    storage: ContextManager = nullcontext(draft.get('ref'))
    if adopt:
        if body.checked != {'detail', 'outside'}:
            raise ValueError('请核对道具细节与选区外的身份姿态')
        edit = core.Edit.model_validate(draft['edit'])
        original, guide, parents = _inputs(project, row, edit)
        if draft.get('job'):
            if row['repair_status'] != 'succeeded':
                raise ValueError('重绘没有成功，不能采用')
            image = review.read_verified(jobfiles.JOBS_DIR, f"{draft['job']}/outputs/sample.png", row['repair_proof'])
            stats = json.loads(row['repair_stats'] or 'null')
            storage = fill.store_png(row['asset_id'], image)
        else:
            image = review.read_verified(config.FILES_DIR, draft['ref'], draft['proof'])
            stats = draft['stats']
        proof, observed = _evidence(row, original, image, edit, guide)
        if proof != body.after or observed != stats:
            raise ValueError('修复证据有变化，不能采用')
        change.update(stats=stats, proof=proof)
        if edit.guide and edit.guide.ref != core.CURRENT:
            ref = edit.guide.ref
            spec['sources'] = {**spec['sources'], ref: (spec.get('repair_refs') or spec['sources'])[ref]}
        for field in ('parents', 'blocked'):
            spec[field] = sorted(set(spec[field]) | parents | {body.proof})
    with storage as ref, transaction() as c:
        fill.authorize(project, actor)
        if adopt:
            _version(c, row, edit)
        spec['repair_history'] = [*spec.get('repair_history', []), dict(change, ref=ref)]
        repo.update_repair(c, row, spec, adopted=(ref, body.after) if adopt else None)
    return dict(action=body.action, status='pending')
