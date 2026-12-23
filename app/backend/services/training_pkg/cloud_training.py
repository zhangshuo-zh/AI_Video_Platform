"""Explicit, opt-in SDXL training with local-only holdout review."""
import hashlib
import json
import secrets
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import access
from db import transaction
import managed_storage as fs
from repositories import training_storage as repo
from repositories.jobs import jobs
from . import checkpoints, cloud_bundle, cloud_ssh, lora_audit, lora_training as train, strength_grid


class Sweep(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan: train.Plan
    review: lora_audit.Review
    profile: str = Field(min_length=1, max_length=48)
    cloud: Literal[True]
    adaptive: bool = Field(default=False, strict=True)
    confirm: str | None = Field(default=None, pattern='^[a-f0-9]{64}$')


@lru_cache(maxsize=4)
def _local_hash(path, identity):
    return cloud_bundle.sha(path)


def current(frozen):
    node = cloud_ssh.node()
    cloud = frozen['cloud']
    if (not node or cloud['node'] != node.fingerprint() or cloud['base_sha'] != node.base_sha
            or cloud['hourly_micros'] != node.hourly_micros or cloud['profile'] != node.profile):
        raise ValueError('云端配置有变化，请重新预检')
    base = train._base(frozen['plan']['base']).resolve()
    if fs.identity(base) != frozen['base'] or _local_hash(base, tuple(frozen['base'])) != node.base_sha:
        raise ValueError('所选本机底模与云端不一致')
    return node


def version(project, frozen):
    evidence = dict(frozen, cloud={k: v for k, v in frozen['cloud'].items() if k != 'id'})
    return hashlib.sha256(json.dumps([project, evidence], sort_keys=True).encode()).hexdigest()


def prepare(project, request):
    node = cloud_ssh.node()
    if not node or request.profile != node.profile:
        raise ValueError('未配置所选的云端训练节点')
    plan = request.plan
    if (plan.steps, plan.save_every, plan.resolution, plan.rank) != (300, 200 if request.adaptive else 100, 512, 8):
        if request.adaptive:
            raise ValueError('强度评测需要 300 步、间隔 200、512 px、Rank 8')
        raise ValueError('云端自动评测需要三档对比预设（300 步、间隔 100、512 px、Rank 8）')
    frozen, problems = train.prepare(project, plan, cloud=True)
    if problems:
        raise ValueError('，'.join(problems))
    review = lora_audit.freeze(project, frozen, request.review)
    lora_audit.resolve(request.review.model)
    frozen['cloud'] = dict(profile=node.profile, node=node.fingerprint(), base_sha=node.base_sha,
                           hourly_micros=node.hourly_micros, audit=review)
    if request.adaptive:
        frozen['cloud']['adaptive'] = True
    info = cloud_ssh.call(current(frozen), 'probe')
    if info.get('base') != node.base_sha:
        raise ValueError('节点实际底模不匹配')
    if not info.get('ready'):
        raise ValueError('云端正在工作或显存不足，请稍后再试')
    return frozen, dict(count=len(plan.samples), images=len(cloud_bundle.view_names(request.adaptive)),
                        issues=[], gpu=info['name'], free_mib=info['free'],
                        hourly_micros=node.hourly_micros, confirm=version(project, frozen))


def submit(project, actor, request):
    if not request.confirm:
        raise ValueError('需要预检并确认上传和费用')
    frozen, result = prepare(project, request)
    if not secrets.compare_digest(result['confirm'], request.confirm):
        raise ValueError('训练集、底模或节点有变动，请重新预检')
    frozen['cloud']['id'] = secrets.token_hex(16)
    return enqueue(project, actor, frozen)


def enqueue(project, actor, frozen):
    signature = version(project, frozen)
    plan = frozen['plan']
    with transaction() as conn:
        previous = repo.active(conn, project, train.PROVIDER, signature)
        if previous:
            return previous['id']
        return jobs.create(dict(project_id=project, execution_mode='cloud', capability='image', kind='image',
                                provider_code=train.PROVIDER, model_code=plan['base'], params=frozen,
                                user_confirmed_cloud=True, created_by=actor, prompt_snapshot=plan['name'],
                                source_version=signature))['id']


def run(job, folder, check, progress, deadline):
    frozen = json.loads(job['params_json'])
    if (job['execution_mode'] != 'cloud' or not job['user_confirmed_cloud']
            or job['source_version'] != version(job['project_id'], frozen)):
        raise ValueError('缺少云端训练确认或任务来源已变化')
    access.ensure(access.recheck_permission(job['created_by'], 'system:config'), job['project_id'], 'write')
    target = current(frozen)
    lora_audit.resolve(frozen['cloud']['audit']['spec']['model'])
    bundle, signature = cloud_bundle.pack(job['project_id'], frozen, folder)
    archive = folder / 'output.zip'
    checksum = cloud_ssh.retrieve(target, frozen['cloud']['id'], signature, bundle, archive, check, progress, deadline)
    return cloud_bundle.unpack(archive, checksum, signature, frozen, folder)


def complete(jid, wid, log_path, paths, elapsed, *, resources):
    """A single terminal write publishes the selected local reviews and one charge."""
    if not resources.get('cloud_run'):
        return jobs.succeed(jid, wid, log_path, paths, elapsed, resources=resources)
    from .lora_compare import PROVIDER

    with transaction() as conn:
        jobs.succeed(jid, wid, log_path, paths, elapsed, resources=resources)
        parent = jobs.get(jid)
        if parent is None:
            raise ValueError('找不到原训练记录')
        cloud = json.loads(parent['params_json'])['cloud']
        spec = cloud['audit']
        repo.record_meter(conn, jid, resources['cloud_run'])
        for mark in strength_grid.steps(cloud.get('adaptive', False)):
            step = mark % 300
            digest = resources['checkpoints'][str(step)] if step else resources['lora_sha256']
            params = dict(training_job_id=jid, digest=digest, step=step, audit=spec, reuse_probes=True)
            jobs.create(dict(project_id=parent['project_id'], execution_mode='local', capability='image',
                             kind='image', provider_code=PROVIDER, model_code=parent['model_code'],
                             created_by=parent['created_by'], prompt_snapshot=f'云端 LoRA · {step or 300} 步本机审核',
                             params=params, source_version=checkpoints.source(jid, digest, step)))
