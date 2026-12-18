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


def category(name):
    if re.match(r'^(tmp|temp)[_.-]', name) or name.endswith(('.tmp', '.partial')):
        return 'temp'
    if re.match(r'^(preview|thumb)[_.-]', name):
        return 'preview'
    if re.match(r'^(intermediate|draft)[_.-]', name):
        return 'intermediate'
    return 'delivery'


def policy():
    return {k: max(1, int(os.getenv('FASTVIDEO_' + k.upper() + '_DAYS', default)))
            for k, default in [('temp', 2), ('preview', 14), ('intermediate', 30)]}


def _describe(job, file, record, protected, days):
    name = file.name
    kind = category(name)
    row = dict(job=job['id'], name=name, kind=kind, pinned=bool(record and record['pinned']),
               archived=False, bytes=0, reason='', proof=[])
    try:
        rel = f"{job['id']}/outputs/{name}"
        path = fs.checked(jobfiles.JOBS_DIR, rel)
        mark = fs.identity(path)
        row.update(bytes=mark[2], proof=list(map(str, mark)))
        if kind == 'delivery' or rel in json.loads(job['result_paths_json'] or '[]'):
            row['reason'] = '正式、待审核或未分类产物'
        elif job['status'] not in ('succeeded', 'failed', 'cancelled'):
            row['reason'] = '任务未结束'
        elif job['id'] in protected or job['rework_of_job_id'] or job['shot_id'] or job['rework_issue_id']:
            row['reason'] = '镜头、引用、审核或返工依赖'
        elif record and (record['archive'] or record['pinned']):
            row['reason'] = '已隔离或手动保留'
        elif not fs.expired(mark[3] / 1e9, 24 * days[kind]):
            row['reason'] = '保留期内'
        elif fs.occupied(path):
            row['reason'] = '正在使用'
    except (ValueError, OSError, TypeError, RuntimeError, subprocess.TimeoutExpired):
        row['reason'] = '无法核实文件身份'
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
            rows.append(dict(job=jid, name=name, kind=category(name), archived=True,
                             bytes=0, reason='已隔离，可恢复', proof=[], pinned=False))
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
