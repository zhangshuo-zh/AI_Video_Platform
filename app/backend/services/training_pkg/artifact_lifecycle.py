"""Only loose derivatives with explicit temporary naming are eligible for isolation."""
import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

import jobfiles
import managed_storage as fs
from db import transaction
from repositories import training_storage as repo


category = fs.category
policy = fs.policy


def _describe(job, file, record, protected, days):
    name = file.name
    kind = category(name)
    row = dict(job=job['id'], name=name, kind=kind, pinned=bool(record and record['pinned']),
               archived=False, bytes=0, reason='', proof=[], provider=job['provider_code'],
               capability=job['capability'], created_at=job['created_at'], status=job['status'])
    try:
        rel = f"{job['id']}/outputs/{name}"
        path = fs.checked(jobfiles.JOBS_DIR, rel)
        mark = fs.identity(path)
        row.update(bytes=mark[2], proof=list(map(str, mark)), modified=mark[3]//10**9)
        if record and record['archive']:
            row['reason'] = '有同名文件待恢复'
            row['proof'] = []
        elif job['provider_code'] in ('sd-scripts','lora-compare') or file.suffix.lower() in fs.WEIGHT_SUFFIXES:
            row['reason'] = '训练、对照或模型权重'
            row['proof'] = []
        elif kind == 'delivery' or rel in json.loads(job['result_paths_json'] or '[]'):
            row['reason'] = '正式、待审核或未分类产物'
        elif job['status'] not in ('succeeded', 'failed', 'cancelled'):
            row['reason'] = '任务未结束'
        elif job['id'] in protected or job['rework_of_job_id'] or job['shot_id'] or job['rework_issue_id']:
            row['reason'] = '镜头、引用、审核或返工依赖'
        elif record and record['pinned']:
            row['reason'] = '手动保留'
        elif not fs.expired(mark[3] / 1e9, 24 * days[kind]):
            row['reason'] = '保留期内'
        elif fs.occupied(path):
            row['reason'] = '正在使用'
    except (ValueError, OSError, TypeError, RuntimeError, subprocess.TimeoutExpired):
        row['reason'] = '无法核实文件身份'
    return row


def _archived(jid, name, record):
    row = dict(job=jid, name=name, kind=category(name), archived=True, recoverable=False,
               updated_at=record['updated_at'], bytes=0, reason='隔离文件不可用，请核查备份', proof=[], pinned=False)
    if not re.fullmatch(r'\.isolated/[a-f0-9]{32}', record['archive']):
        return row
    try:
        archived = fs.checked(jobfiles.JOBS_DIR, record['archive'])
        row['bytes'] = fs.identity(archived)[2]
        original = fs.checked(jobfiles.JOBS_DIR, f'{jid}/outputs/{name}')
        if os.path.lexists(original):
            row['reason'] = '原位置已有同名文件，不覆盖'
        elif not original.parent.is_dir():
            row['reason'] = '原目录不可用，请核查作业'
        elif record['proof']:
            row.update(reason='可恢复，操作时校验内容', recoverable=True)
    except (ValueError, RuntimeError, OSError):
        pass
    return row


def preview(project):
    rows: list[dict] = []
    days = policy()
    protected, saved, project_jobs = repo.storage_snapshot(project)
    for job in project_jobs:
        try:
            out = fs.checked(jobfiles.JOBS_DIR, f"{job['id']}/outputs")
            if out.is_dir():
                rows.extend(_describe(job, f, saved.get((job['id'], f.name)), protected, days)
                            for f in out.iterdir() if not f.is_dir() or f.is_symlink())
        except (ValueError, OSError, RuntimeError):
            continue
    for (jid, name), r in saved.items():
        if r['archive']:
            rows.append(_archived(jid, name, r))
    return dict(**fs.summary(rows), days=days)


def change(project, actor, body):
    jid, name, action = body.job, body.name, body.action
    if Path(name).name != name or name in ('', '..', '.') or '\\' in name:
        raise ValueError('文件名无效')
    root = jobfiles.JOBS_DIR
    rel = f'{jid}/outputs/{name}'
    original = fs.checked(root, rel)
    committed = False
    moved = None
    try:
        with transaction() as conn:
            job, record = repo.item(conn, project, jid, name)
            if not job:
                raise ValueError('作业不属于当前项目')
            archive = record['archive'] if record else None
            digest = None
            if action == 'restore':
                if not archive or not re.fullmatch(r'\.isolated/[a-f0-9]{32}', archive):
                    raise ValueError('没有隔离记录')
                source, target = archive, original
            else:
                if archive or not body.proof or fs.identity(original) != body.proof:
                    raise ValueError('文件已变化，重新预览')
                if action == 'isolate':
                    row = _describe(job, original, record, repo.protection(conn, project), policy())
                    if row['reason']:
                        raise ValueError(row['reason'])
                    folder = fs.checked(root, '.isolated')
                    folder.mkdir(mode=0o700, exist_ok=True)
                    archive = '.isolated/' + uuid.uuid4().hex
                    source, target = rel, fs.checked(root, archive)
            if action in ('isolate', 'restore'):
                with fs.locked(root, source, body.proof if action == 'isolate' else None) as (src, stream, verify):
                    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                    if action == 'restore':
                        if os.path.lexists(target):
                            raise ValueError('原位置已有同名文件，未覆盖，隔离副本已保留')
                        if digest != record['proof']:
                            raise ValueError('隔离文件校验失败')
                        archive = None
                    fs.audit(root, 'intent-' + action, actor=actor, src=source, dst=str(target.relative_to(root)))
                    verify()
                    os.link(src, target, follow_symlinks=False)
                    try:
                        src.unlink()
                    except OSError:
                        target.unlink()
                        raise
                    moved = (src, target)
            repo.record(conn, jid, name, action, archive, digest, actor)
            fs.audit(root, action, actor=actor, job=jid, name=name, archive=archive)
        committed = True
    finally:
        if not committed and moved:
            src, target = moved
            os.link(target, src, follow_symlinks=False)
            target.unlink()
    return {'ok': True}
