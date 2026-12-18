"""Only platform-owned, completed download receipts may authorize removing chunks."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

import managed_storage as fs


def root():
    from config import DB_PATH
    return Path(os.getenv('FASTVIDEO_DOWNLOAD_DIR') or DB_PATH.parent / 'model-downloads')


def receive(name, digest, chunks):
    """Publish without replacing an existing weight. Interrupted downloads keep their parts."""
    if (not re.fullmatch(r'[a-zA-Z0-9_-][\w.-]{0,160}', name)
            or not re.fullmatch('[0-9a-f]{64}', digest)):
        raise ValueError('文件名或 SHA-256 无效')
    base = root()
    base.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    folder = fs.checked(base, token)
    folder.mkdir(mode=0o700)
    parts = []
    total = 0
    with (folder / 'assembling').open('xb') as target:
        for n, chunk in enumerate(chunks):
            if not chunk:
                continue
            path = folder / f'{n}.chunk'
            with path.open('xb') as f:
                f.write(chunk)
            parts.append([total, fs.identity(path)])
            target.write(chunk)
            total += len(chunk)
    with (folder / 'assembling').open('rb') as assembled:
        if not total or hashlib.file_digest(assembled, 'sha256').hexdigest() != digest:
            raise ValueError('完整权重摘要不匹配，保留分片')
    os.link(folder / 'assembling', base / name)
    (folder / 'assembling').unlink()
    data = dict(owner='fv-download-v1', state='verified', sha=digest, name=name,
                weight=fs.identity(base / name), parts=parts)
    with (folder / 'receipt.json').open('x') as f:
        json.dump(data, f)
    return inspect(token, execute=True)


def inspect(token, *, execute=False, expected=None):
    row = dict(id=token, bytes=0, removed=0, reason='')
    try:
        if not re.fullmatch('[0-9a-f]{32}', token):
            raise ValueError('未登记的下载')
        base = root()
        with fs.locked(base, token + '/receipt.json') as (_, source, receipt_ok):
            data = json.load(source)
            if (data['owner'] != 'fv-download-v1' or data['state'] != 'verified'
                    or not re.fullmatch(r'[a-zA-Z0-9_-][\w.-]{0,160}', data['name'])):
                raise ValueError('未完成或仍可续传')
            row.update(name=data['name'], proof=hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())
            if expected is not None and row['proof'] != expected:
                raise ValueError('记录变化，重新预览')
            with fs.locked(base, data['name'], data['weight']) as (_, weight, weight_ok):
                candidates = []
                cursor = 0
                for n, (offset, mark) in enumerate(data['parts']):
                    if offset != cursor or mark[2] <= 0:
                        raise ValueError('分片区间无效')
                    cursor += mark[2]
                    rel = f'{token}/{n}.chunk'
                    if os.path.lexists(base / rel):
                        candidates.append((rel, offset, mark))
                if not candidates:
                    raise ValueError('无剩余分片')
                if cursor != data['weight'][2] or hashlib.file_digest(weight, 'sha256').hexdigest() != data['sha']:
                    raise ValueError('完整模型校验未通过')
                for rel, offset, mark in candidates:
                    with fs.locked(base, rel, mark) as (path, part, part_ok):
                        weight.seek(offset)
                        while chunk := part.read(1024 * 1024):
                            if weight.read(len(chunk)) != chunk:
                                raise ValueError('分片与权重区间不一致')
                        part_ok()
                        weight_ok()
                        receipt_ok()
                        row['bytes'] += mark[2]
                        if execute:
                            fs.audit(base, 'part-remove-intent', part=rel, proof=row['proof'])
                            part_ok()
                            path.unlink()
                            row['removed'] += mark[2]
                            fs.audit(base, 'part-removed', part=rel, size=mark[2])
    except (OSError, ValueError, IndexError, TypeError, KeyError, AttributeError, RuntimeError, subprocess.TimeoutExpired):
        row['reason'] = '未登记、未完成、仍占用或校验失败，保留其余分片'
    return row


def preview():
    base = root()
    if not base.is_dir() or base.is_symlink():
        return fs.summary([])
    return fs.summary([inspect(f.name) for f in base.iterdir()
                       if f.is_dir() or f.name.endswith(('.part', '.chunk', '.incomplete'))])
