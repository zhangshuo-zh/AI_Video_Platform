"""Evidence and one-way decisions for training supplements, scoped to the owning project."""
from __future__ import annotations

import json
import time
from contextlib import nullcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import config
import jobfiles
import managed_storage as fs
from db import transaction
from repositories import training_props, training_supplements as repo
from services.asset_vision_transport import _VisionError
from . import pose_control, profile_review, prop_parts, dataset_labels, sample_fill as fill, training_images as images

ACTIVE = {'queued', 'starting', 'running', 'cancel_requested'}
DIMENSIONS = ('identity', 'pose', 'costume', 'prop')
STATES = ('match', 'mismatch', 'uncertain')
INSTRUCTION = """Compare image 2 to the character in image 1 as a new training example.
identity means the same face and hair color. pose means the target pose, direction, framing and
expression. costume means consistent outfit and accessories. prop means correct physical side,
attachment or gripping for visible props. Judge left and right on the wearer for accessories,
screen direction of the nose for pose. Do not copy errors from image 1. Return uncertain for
invisible parts or insufficient evidence. Return JSON only. Target and accessory guide: """


class Inspect(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(pattern='^[0-9a-f]{64}$')
    proof: str = Field(pattern='^[0-9a-f]{64}$')


class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['approve', 'reject']
    proof: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    checked: set[Literal['identity', 'pose', 'costume', 'prop']] = Field(default_factory=set)
    profile_checked: set[Literal['people', 'direction', 'mount']] = Field(default_factory=set)
    note: str = Field(default='', max_length=300)


def overview(project):
    catalog = training_props.catalog(project)
    items = []
    for row in repo.rows(project):
        spec = row['spec']
        proof = row['proof'] or (row['job_proof'] if row['job_status'] == 'succeeded' else None)
        identity = spec.get('identity')
        summary = None
        if identity:
            summary = dict(mode=identity['selection']['mode'], portrait=identity['selection']['portrait'],
                           detail=identity['selection']['detail'], adapter=(identity['lora'] or {}).get('name'))
        draft = row['status'] == 'pending' and spec.get('repair')
        repair = None
        if draft:
            state = (row['repair_status'] or 'failed') if draft.get('job') else 'succeeded'
            repair = dict(ticket=draft['ticket'], edit=draft['edit'], job=draft.get('job'), ref=draft.get('ref'),
                          status=state, error=row['repair_error'],
                          proof=(draft.get('proof') or row['repair_proof']) if state == 'succeeded' else None,
                          stats=draft.get('stats') or json.loads(row['repair_stats'] or 'null'))
        versions = spec.get('repair_history', [])
        available = prop_parts.visible(catalog, row) if row['status'] == 'pending' else []
        items.append(dict(templates=available, repair=repair, repair_count=sum(v['action']=='adopt' for v in versions),
                          repair_refs=list(spec.get('repair_refs', spec['sources'])) if row['status']=='pending' else [],
                          constraints=spec.get('constraints'), identity=summary, id=row['id'], asset=row['asset_id'], name=row['name'], slot=row['slot'],
                          label=spec['label'], pose=spec.get('control', {}).get('mode', 'none'),
                          anchor=spec['anchor'], guide=spec['guide'], ref=row['ref'],
                          status=row['status'], job=row['job_id'], job_status=row['job_status'],
                          error=row['error_message'], proof=proof, note=row['note'],
                          inspection=json.loads(row['inspected_json'] or 'null')))
    return items


def pending(project, key, *, repairing=False):
    rows = repo.rows(project, key)
    if not rows or rows[0]['status'] != 'pending':
        raise ValueError('候选不存在或已审核，请刷新')
    if not repairing and rows[0]['spec'].get('repair'):
        raise ValueError('请先完成局部修复对照或放弃修复')
    return rows[0]


def read_verified(root, path, expected):
    with fs.locked(root, path, exclusive=False) as (_, stream, verify):
        candidate = images.decode(stream)
        if images.image_digest(candidate) != expected:
            raise ValueError('候选图片内容变化，请退回')
        verify()
    return candidate


def verified(project, row, proof):
    spec = row['spec']
    if row['ref']:
        root, path, expected = config.FILES_DIR, row['ref'], row['proof']
    else:
        if row['job_status'] != 'succeeded':
            raise ValueError('生成尚未成功，不能审核')
        root, path, expected = jobfiles.JOBS_DIR, f"{row['job_id']}/outputs/sample.png", row['job_proof']
    if not expected or proof != expected or proof in spec['blocked']:
        raise ValueError('候选摘要不匹配或与已有图片重复')
    anchor = fill.reference(project, row['asset_id'], spec)
    return anchor, read_verified(root, path, proof)


def inspect(project, key, actor, body):
    row = pending(project, key)
    anchor, image = verified(project, row, body.proof)
    spec = row['spec']
    address = images.resolve(body.model)
    fields = dict.fromkeys(DIMENSIONS, STATES)
    profile = special = None
    encoded = images.jpeg(image)
    try:
        dims = images.recognize(address, [images.jpeg(anchor), encoded],
                                INSTRUCTION + spec['prompt'] + ' / ' + spec['guide'], fields, time.monotonic() + 110)
        if spec.get('constraints'):
            special = profile_review.inspect(address, encoded, spec['slot'], spec['constraints']['attributes']['hip'],
                                             time.monotonic() + 110)
            if spec.get('depth_ref'):
                depth = pose_control.verified_depth(row['asset_id'], spec['depth_ref'], spec['control']['depth'])
                profile_review.align(special, image, depth)
            profile_review.merge(dims, special)
        elif spec['slot'] in ('left', 'right') and dims['pose'] == 'match':
            dims['pose'], profile = dataset_labels.check_profile(address, encoded, spec['slot'], time.monotonic() + 110)
    except _VisionError as exc:
        raise ValueError('本机视觉模型暂时无法审核，可重试或逐图目视核对') from exc
    report = dict(model=address[1], dimensions=dims, proof=body.proof, actor=actor)
    if special:
        report['special'] = special
    if profile:
        report['profile'] = profile
    with transaction() as c:
        fill.authorize(project, actor, submit=True)
        if pending(project, key)['spec_json'] != row['spec_json']:
            raise ValueError('候选已经更新，请重新预审')
        repo.record_check(c, key, report)
    return report


def decide(project, key, actor, body):
    row = pending(project, key)
    if row['job_status'] in ACTIVE:
        raise ValueError('补图仍在运行，请先取消作业')
    approve = body.action == 'approve'
    spec = row['spec']
    if approve:
        if body.checked != set(DIMENSIONS):
            raise ValueError('请逐项核对角色、姿态、服装与道具挂点或遮挡')
        if spec.get('constraints') and body.profile_checked != {'people', 'direction', 'mount'}:
            raise ValueError('还需逐项确认单人、朝向和佩剑挂点')
        inspection = json.loads(row['inspected_json'] or 'null')
        if inspection and (inspection['proof'] != body.proof or
                           (set(inspection['dimensions'].values()) != {'match'} and not body.note)):
            raise ValueError('存在视觉分歧，请填写目视复核依据')
        _, image = verified(project, row, body.proof)
    elif spec.get('repair_history') and body.proof != (row['proof'] or row['job_proof']):
        raise ValueError('候选版本已变化，请刷新')
    elif not body.note:
        raise ValueError('请说明退回原因，方便下次补图')
    copy = approve and not row['ref']
    storage = fill.store_png(row['asset_id'], image) if copy else nullcontext(row['ref'])
    with storage as ref, transaction() as c:
        fill.authorize(project, actor)
        current = pending(project, key)
        if current['spec_json'] != row['spec_json'] or (approve and current['inspected_json'] != row['inspected_json']):
            raise ValueError('审核依据已变化，请刷新后重新核对')
        if approve:
            accepted = [r for r in repo.rows(project, approved=True) if r['asset_id'] == row['asset_id']]
            if any(r['proof'] == body.proof for r in accepted):
                raise ValueError('该图片已在训练样本中')
            if spec['slot'] != 'correct' and any(r['slot'] == 'correct' and
                    r['spec']['anchor'] in spec['sources'] for r in accepted):
                raise ValueError('参考图已经修正，请重新补图')
        status = 'approved' if approve else 'rejected'
        repo.decide(c, row, actor, status, ref, body.proof if approve else row['proof'], body.note)
    return dict(status=status, ref=ref)
