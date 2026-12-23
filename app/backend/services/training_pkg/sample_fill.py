"""Turn verified training gaps into isolated, reviewable local jobs or external drafts."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

import access
import config
import managed_storage as fs
from db import transaction
from repositories import training_storage as store, training_supplements as repo
from repositories.jobs import jobs
from . import character_constraints as constraints, dataset_diagnosis as diagnosis, identity_control, identity_refs, local_render, lora_training as train, pose_control, sample_slots, training_images

PROVIDER = 'lora-sample'


class Batch(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    dataset: diagnosis.Dataset
    anchor: str = Field(min_length=3, max_length=512)
    companion: str | None = Field(default=None, max_length=512)
    slots: list[str] = Field(min_length=1, max_length=10)
    base: Literal['noobai-xl', 'sdxl'] = 'noobai-xl'
    seed: int = Field(default=42, ge=0, le=2147483600)
    prompt: str = Field(default='', max_length=768)
    pose: pose_control.Mode = 'none'
    identity: identity_refs.Selection | None = None
    attributes: constraints.Attributes | None = None
    sides_checked: bool = Field(default=False, strict=True)


def authorize(project, actor, *, submit=False):
    user = access.recheck_permission(actor, 'system:config')
    access.ensure(user, project, 'write')
    if submit:
        access.recheck_permission(actor, 'job:submit')


def appearance(project, asset):
    row = store.character(project, asset)
    if not row:
        raise ValueError('当前角色已不可用')
    raw = row['appearance_attrs'] or '{}'
    attrs = json.loads(raw)
    details = ', '.join(v for v in attrs.values() if isinstance(v, str)) if isinstance(attrs, dict) else ''
    english = (row['consistency_prompt_en'] or '').strip()
    return hashlib.sha256((raw + '\n' + english).encode()).hexdigest(), (english or details)[:3000]


def plans(project, batch, imported):
    if batch.dataset.model or len(set(batch.slots)) != len(batch.slots):
        raise ValueError('请使用已有诊断结果，每个用途只选一次')
    if batch.attributes:
        if batch.prompt or not set(batch.slots) <= set(pose_control.KEYPOINTS):
            raise ValueError('分项属性仅用于侧身，不能与自由提示词混用')
        if not imported and (not batch.identity or batch.pose != 'depth'):
            raise ValueError('分项生成需要身份参考和单向深度图')
    if batch.identity and (imported or batch.pose == 'none'):
        raise ValueError('身份参考仅用于指定侧身姿态的本机生成')
    if batch.pose != 'none':
        if imported or not set(batch.slots) <= set(pose_control.KEYPOINTS):
            raise ValueError('姿态控制仅适用于本机生成左、右全身侧身')
        if 'depth' in pose_control.PRESETS[batch.pose] and len(batch.slots) != 1:
            raise ValueError('深度图仅对应一个方向，请分别提交')
    if batch.companion and not imported:
        raise ValueError('本机图生图仅支持一张主参考')
    if 'correct' in batch.slots and len(batch.slots) > 1:
        raise ValueError('请先单独修正正面，审核后再补其他图')
    report = diagnosis.diagnose(project, batch.dataset)
    if any(p['kind'] == '像素重复' or (p['split'] and p['kind'] == '同源裁切') for p in report['pairs']):
        raise ValueError('请先排除重复图及跨组同源图')
    if report['guide'].get('compare') is not None and 'correct' not in batch.slots and not batch.sides_checked:
        raise ValueError('请先对照角色自身左右核对挂件，如有冲突先修正正面')
    aid = batch.dataset.samples[0].asset
    names, approved = train.inventory(project)
    refs = {s.ref: row for s, row in zip(batch.dataset.samples, report['rows']) if not s.holdout and not s.crop}
    sources = [batch.anchor] + ([batch.companion] if batch.companion else [])
    if batch.identity:
        sources = list(dict.fromkeys(sources + batch.identity.sources()))
    if any(ref not in refs for ref in sources) or len(set(sources)) != len(sources):
        raise ValueError('参考必须是本次已选的独立训练原图，不能使用留出或裁切')
    if 'correct' in batch.slots and batch.anchor in approved:
        raise ValueError('请选择原始正面图作为修正对象')
    parents = {refs[ref]['source'] for ref in sources}
    for ref in sources:
        if ref in approved:
            parents.update(approved[ref]['spec']['parents'])
    identity = None
    if batch.identity:
        identity = identity_refs.snapshot(project, aid, batch.base, batch.identity)
        if identity['lora']:
            parents.update(identity['lora']['parents'])
        if any(r['holdout'] and r['source'] in parents for r in report['rows']):
            raise ValueError('身份参考或 LoRA 的训练来源与留出图重合')
    blocked = sorted({r[k] for r in report['rows'] for k in ('source', 'proof')} | parents)
    version, attrs = appearance(project, aid)
    targets = {t['slot']: t for t in report['slots']}
    targets['correct'] = sample_slots.target('correct')
    specs = []
    for slot in batch.slots:
        if slot not in targets:
            raise ValueError('所选用途与诊断缺口不一致，请重新诊断')
        target = targets[slot]
        caption = names[aid][0][:80] + ', ' + target['prompt']
        positive = ', '.join(v for v in (target['prompt'], batch.prompt or attrs, 'solo, detailed costume') if v)
        specs.append(dict(**target, anchor=batch.anchor, sources={k: refs[k]['source'] for k in sources},
                          parents=sorted(parents), blocked=blocked, version=version, guide=report['guide'].get('accessories', ''),
                          caption=caption, positive=positive, seed=batch.seed + list(sample_slots.SLOTS).index(slot),
                          base=batch.base, imported=imported))
        if batch.attributes:
            frozen = constraints.snapshot(batch.attributes, slot)
            specs[-1].update(constraints=frozen, positive=frozen['positive'])
        if identity:
            specs[-1]['identity'] = identity
        specs[-1]['repair_refs'] = {ref: row['source'] for ref, row in refs.items()}
    return aid, specs


def references(project, aid, spec, *, for_render=False):
    if spec['version'] != appearance(project, aid)[0]:
        raise ValueError('角色设定已变更，请退回后重新诊断')
    samples = [train.Sample(asset=aid, ref=ref, caption='reference') for ref in spec['sources']]
    selected = {}
    choice = spec['identity']['selection'] if for_render and spec.get('identity') else None
    wanted = {choice['portrait'], choice['detail']} if choice else {spec['anchor']}

    def keep(index, image, source, proof):
        ref = samples[index].ref
        if ref in wanted:
            if choice:
                image.thumbnail((1536, 1536))
                image.info.clear()
            selected[ref] = image

    proofs = train.frames(project, SimpleNamespace(samples=samples), observe=keep)
    if proofs != list(spec['sources'].values()):
        raise ValueError('补图的参考内容已变化，请退回后重新诊断')
    return selected


def reference(project, aid, spec):
    return references(project, aid, spec)[spec['anchor']]


@contextmanager
def store_png(aid, image):
    ref = f'{aid}/training-{uuid.uuid4().hex}.png'
    path = fs.checked(config.FILES_DIR, ref)
    # Never accept a caller-provided destination or expose metadata from an uploaded file.
    image.info.clear()
    with path.open('xb') as stream:
        committed = False
        try:
            image.save(stream, 'PNG')
            if stream.tell() > 32 * 1024**2:
                raise ValueError('转为 PNG 后超过 32 MiB')
            stream.flush()
            yield ref
            committed = True
        finally:
            if not committed and path.exists() and os.path.samestat(os.fstat(stream.fileno()), path.lstat()):
                path.unlink()


def parse_batch(payload):
    try:
        return Batch.model_validate_json(payload)
    except ValueError as exc:
        raise ValueError('补图清单格式错误，请重新诊断') from exc


def accept_upload(project, actor, payload, stream):
    batch = parse_batch(payload)
    if len(batch.slots) != 1:
        raise ValueError('每次导入一张候选')
    aid, (spec,) = plans(project, batch, True)
    image = training_images.decode(stream, remaining=32000000)
    proof = training_images.image_digest(image)
    if proof in spec['blocked']:
        raise ValueError('候选与已有样本或留出图重复')
    with store_png(aid, image) as ref, transaction() as c:
        authorize(project, actor)
        repo.available(c, project, aid, batch.slots)
        if any(r['proof'] == proof and r['asset_id'] == aid and r['status'] != 'rejected' for r in repo.rows(project)):
            raise ValueError('已存在相同候选')
        return dict(id=repo.insert(c, aid, spec, actor, ref=ref, proof=proof))


def enqueue_depth(project, actor, payload, stream):
    batch = parse_batch(payload)
    if 'depth' not in pose_control.PRESETS[batch.pose]:
        raise ValueError('请明确选择深度控制模式')
    aid, specs = plans(project, batch, False)
    image = pose_control.depth_map(stream)
    proof = training_images.image_digest(image)
    if proof in specs[0]['blocked']:
        raise ValueError('请勿将训练图或留出图用作深度图')
    with store_png(aid, image) as ref:
        return queue_plans(project, actor, batch, aid, specs, dict(ref=ref, proof=proof))


def enqueue(project, actor, batch):
    return queue_plans(project, actor, batch, *plans(project, batch, False))


def queue_plans(project, actor, batch, aid, specs, depth=None):
    for spec in specs:
        if batch.pose != 'none':
            spec['control'] = pose_control.snapshot(batch.pose, spec['slot'], depth and depth['proof'])
            if depth:
                spec['blocked'].append(depth['proof'])
    local_render.endpoint()
    base = fs.identity(train._base(batch.base).resolve())
    ids = []
    with transaction() as c:
        authorize(project, actor, submit=True)
        repo.available(c, project, aid, batch.slots)
        for spec in specs:
            params = dict(asset=aid, spec=spec, base=base)
            signature = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
            jid = jobs.create(dict(project_id=project, execution_mode='local', capability='image', kind='image',
                                   provider_code=PROVIDER, model_code=batch.base, params=params, created_by=actor,
                                   source_version=signature, prompt_snapshot='训练补图 · ' + spec['label']))['id']
            # The candidate owns the map. Jobs retain its digest, so deleting
            # the asset can retire the file without leaving an orphan job reference.
            record = dict(spec, depth_ref=depth['ref']) if depth else spec
            repo.insert(c, aid, record, actor, job=jid)
            ids.append(jid)
    return dict(jobs=ids)


def generate(job, folder, run):
    project = job['project_id']
    authorize(project, job['created_by'], submit=True)
    params = json.loads(job['params_json'])
    aid, spec = params['asset'], params['spec']
    pending: dict = next((r['spec'] for r in repo.rows(project) if r['job_id'] == job['id']
                    and r['asset_id'] == aid and r['status'] == 'pending'), {})
    depth_ref = pending.pop('depth_ref', None)
    if not pending or pending != spec:
        raise ValueError('补图任务已失效')
    if fs.identity(train._base(spec['base']).resolve()) != params['base']:
        raise ValueError('补图底模已变更')
    selected = references(project, aid, spec, for_render=True)
    plan = SimpleNamespace(base=spec['base'], seed=spec['seed'], resolution=768,
                           samples=[SimpleNamespace(caption=spec['positive'])])
    identity = spec.get('identity')
    control = spec.get('control')
    maps = pose_control.verified_maps(aid, spec['slot'], control, depth_ref) if control else {}
    controls = {}
    init = None
    if identity:
        if not control:
            raise ValueError('缺少身份参考对应的侧身姿态')
        pictures = identity_refs.verified(project, aid, spec['base'], identity, selected)
        adapter = identity['lora']['name'] if identity['lora'] else None
        workflow = local_render.graph(plan, adapter)
    else:
        pictures = {}
        workflow = local_render.graph(plan)
        image = selected[spec['anchor']]
        image.thumbnail((1024, 1024))
        if control:
            image.thumbnail(pose_control.SIZE)
            canvas = Image.new('RGB', pose_control.SIZE, image.getpixel((0, 0)))
            canvas.paste(image, tuple((a-b)//2 for a, b in zip(canvas.size, image.size)))
            image = canvas
        init = folder / 'anchor.png'
        image.save(init)
        local_render.use_reference(workflow, '__UPLOADED_IMAGE__', .5 if spec['slot'] == 'correct' else .82)
    if spec.get('constraints'):
        constraints.apply(workflow, spec['constraints'], spec['slot'])
    if maps:
        pose_control.apply(workflow, control['mode'], {key: f'__CONTROL_{key}__' for key in maps})
    if pictures:
        identity_control.apply(workflow, identity['selection']['mode'],
                               {key: f'__CONTROL_{key}__' for key in pictures})
    for key, picture in {**maps, **pictures}.items():
        controls[key] = folder / f'control-{key}.png'
        picture.save(controls[key])
        if key in pictures and controls[key].stat().st_size > 4 * 1024**2:
            picture.thumbnail((1024, 1024))
            picture.save(controls[key])
    output = local_render.render(run, folder, 'sample', local_render.endpoint(), workflow, init=init, controls=controls)
    with output.open('rb') as stream:
        proof = training_images.image_digest(training_images.decode(stream))
    if proof in spec['blocked']:
        raise ValueError('生成图与训练或留出图重复，请更换种子')
    return output, proof
