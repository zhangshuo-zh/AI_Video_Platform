"""Same seed, same prompt, local ComfyUI only. Publish only after explicit review."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

import jobfiles
import managed_storage as fs
from db import transaction
from repositories import training_storage as repo
from repositories.jobs import jobs
from .local_render import endpoint as endpoint, graph as graph, render
from . import lora_audit as audit, lora_training as train

PROVIDER = 'lora-compare'


def enqueue(project, jid, actor, review=None):
    row, _, digest = train.candidate(project, jid)
    endpoint()
    params = dict(training_job_id=jid, digest=digest)
    if review:
        params['audit'] = audit.freeze(project, json.loads(row['params_json']), review)
        audit.resolve(review.model)
    with transaction() as c:
        approval = repo.approval(c, jid)
        if approval and approval['tier'] == 'release':
            raise ValueError('正式版证据已冻结，请使用新的训练任务')
        previous = repo.active(c, project, PROVIDER, f'{jid}:{digest}')
        if previous:
            current = jobs.get(previous['id'])
            if not current or json.loads(current['params_json']) != params:
                raise ValueError('另有不同对照正在进行，请完成后再提交')
            return previous['id']
        return jobs.create(dict(project_id=project, execution_mode='local', capability='image', kind='image',
                                provider_code=PROVIDER, model_code=row['model_code'], created_by=actor,
                                prompt_snapshot='LoRA 多维审核' if review else 'LoRA 对照', params=params,
                                source_version=f'{jid}:{digest}'))['id']


def publish_copy(source, digest, target):
    folder = train.runtime()[3]
    if folder.is_symlink() or target.parent != folder:
        raise ValueError('LoRA 目录异常')
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        staged = Path(temp) / 'weights.tmp'
        shutil.copyfile(source, staged)
        if train.validate(staged) != digest:
            raise ValueError('复制后校验失败')
        os.link(staged, target)


def run_comparison(job, folder, run):
    data = json.loads(job['params_json'])
    source, path, digest = train.candidate(job['project_id'], data['training_job_id'])
    if data['digest'] != digest:
        raise ValueError('预览候选已变化')
    frozen = json.loads(source['params_json'])
    plan = train.Plan.model_validate(frozen['plan'])
    if fs.identity(train._base(plan.base).resolve()) != frozen['base']:
        raise ValueError('预览底模变化')
    spec = data.get('audit')
    review = audit.Review.model_validate(spec['spec']) if spec else None
    plans = [plan]
    if review:
        if audit.freeze(job['project_id'], frozen, review, folder) != spec:
            raise ValueError('留出图发生变化，请重新提交审核')
        audit.resolve(review.model)
        plans = [plan.model_copy(update=dict(samples=[sample], seed=plan.seed + i + 1))
                 for i, sample in enumerate(review.samples)]
    address = endpoint()
    preview = train.runtime()[3] / f'fv-preview-{uuid.uuid4().hex}.safetensors'
    publish_copy(path, digest, preview)
    marker = fs.identity(preview)
    try:
        results = []
        for i, name in enumerate(output_names(bool(review))):
            adapter = preview.name if i % 2 else None
            results.append(render(run, folder, name, address, graph(plans[i // 2], adapter)))
        return results, digest
    finally:
        if preview.exists() and fs.identity(preview) == marker:
            preview.unlink()


def output_names(multi):
    return [f'{side}{suffix}' for suffix in (('', '-2', '-3') if multi else ('',))
            for side in ('before', 'after')]


def _verify(project, jid, digest, compare_id, frozen, release):
    from hashlib import file_digest
    row = repo.latest(project, jid, digest)
    if not row or row['id'] != compare_id or row['status'] != 'succeeded':
        raise ValueError('请先完成并核对最新一组对照图')
    comparison = jobs.get(compare_id)
    if comparison is None:
        raise ValueError('对照记录不存在')
    evidence = json.loads(comparison['resources_json'])
    spec = json.loads(comparison['params_json']).get('audit')
    proof = evidence.get('comparison')
    names = output_names(bool(spec))
    if evidence.get('candidate_sha256') != digest or not isinstance(proof, list) or len(proof) != len(names):
        raise ValueError('候选或对照证据不完整')
    for i, side in enumerate(names):
        with fs.locked(jobfiles.JOBS_DIR, f'{compare_id}/outputs/{side}.png', exclusive=False) as (_, fp, verify):
            if file_digest(fp, 'sha256').hexdigest() != proof[i]:
                raise ValueError('对照图发生变化，请重做对照')
            verify()
    if release:
        if not spec:
            raise ValueError('正式版需要三组留出图多维审核')
        review = audit.Review.model_validate(spec['spec'])
        if not audit.eligible(evidence.get('audit'), review):
            raise ValueError('自动审核存在风险或证据不足，不能发布正式版')
        if (audit.freeze(project, frozen, review) != spec
                or fs.identity(train._base(frozen['plan']['base']).resolve()) != frozen['base']):
            raise ValueError('底模或样本变化，请重新核验')


def approve(project, jid, actor, compare_id, tier='trial'):
    source, path, digest = train.candidate(project, jid)
    frozen = json.loads(source['params_json'])
    plan = train.Plan.model_validate(frozen['plan'])
    name = train.adapter_name(plan, jid, digest)
    target = train.runtime()[3] / name
    committed = False
    made = None
    try:
        with transaction() as c:
            previous = repo.approval(c, jid)
            if previous:
                if previous['name'] != name or previous['digest'] != digest or train.validate(target) != digest:
                    raise ValueError('已入库文件变化，请人工核查')
                if tier == 'trial' or previous['tier'] == 'release':
                    return name
                _verify(project, jid, digest, compare_id, frozen, True)
                repo.promote(c, jid, actor, compare_id)
                return name
            if tier != 'trial':
                raise ValueError('请先审核并保存试验版')
            _verify(project, jid, digest, compare_id, frozen, False)
            publish_copy(path, digest, target)
            made = fs.identity(target)
            repo.approve(c, jid, digest, name, actor, compare_id)
        committed = True
    finally:
        if not committed and made and fs.identity(target) == made:
            target.unlink()
    return name


def overview(project):
    result = train.dashboard(project)
    for task in result['tasks']:
        if task['status'] == 'succeeded':
            digest = task.pop('digest')
            row = repo.latest(project, task['id'], digest)
            task['comparison'] = None
            if row:
                item = dict(row)
                report = json.loads(item.pop('audit') or 'null')
                spec = json.loads(item.pop('spec') or 'null')
                if spec:
                    review = audit.Review.model_validate(spec['spec'])
                    item.update(audit=report, samples=spec['spec']['samples'], require_prop=review.require_prop,
                                eligible=audit.eligible(report, review))
                task['comparison'] = item
    return result
