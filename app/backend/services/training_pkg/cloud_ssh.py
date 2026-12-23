"""Private, server-selected node. No shell, client-supplied host, credentials or scripts."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

from pydantic import BaseModel, ConfigDict, Field

import config


class Node(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    profile: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{0,47}$')
    host: str = Field(pattern=r'^[A-Za-z0-9][a-zA-Z0-9.-]{0,251}$')
    user: str = Field(pattern=r'^[a-z_][a-z0-9_-]{0,31}$')
    port: int = Field(ge=1, le=65535)
    root: str = Field(pattern=r'^(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+$')
    python: str = Field(pattern=r'^(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+$')
    hourly_micros: int = Field(ge=1, le=10**10)
    base_sha: str = Field(pattern=r'^[a-f0-9]{64}$')

    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def node():
    path = config.DB_PATH.parent / 'training-cloud.json'
    try:
        if not path.is_symlink() and path.is_file() and not path.stat().st_mode & 0o077 and path.stat().st_uid == os.getuid():
            return Node.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        pass
    return None


def call(target, action, token=None, signature=None, *, src=None, dest=None):
    cmd = ['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
           '-oForwardAgent=no', '-oClearAllForwardings=yes', '-oConnectTimeout=10',
           '-p', str(target.port), target.user+'@'+target.host, target.python, target.root+'/agent.py', action]
    if action != 'probe':
        if (action not in ('start', 'status', 'fetch', 'cancel') or not re.fullmatch('[a-f0-9]{32}', token or '')
                or not re.fullmatch('[a-f0-9]{64}', signature or '')):
            raise ValueError('云端实验标识错误')
        cmd.extend([token, signature])
    try:
        result = subprocess.run(cmd, stdin=src or subprocess.DEVNULL, stdout=dest or subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=480 if dest else 120 if src else 45, check=True)
        if dest is None:
            response = json.loads(result.stdout)
            if isinstance(response, dict):
                return response
            raise ValueError
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise ValueError('云端节点连接或回执异常，请核对原任务，勿重复提交') from exc


def retrieve(target, token, signature, bundle, destination, check, progress, deadline):
    from worker_pkg.helpers import Cancelled

    def remote(action, **kwargs):
        return call(target, action, token, signature, **kwargs)

    def verify():
        try:
            check()
            if deadline and time.monotonic() >= deadline:
                raise TimeoutError
        except (Cancelled, TimeoutError) as exc:
            try:
                remote('cancel')
            except ValueError:
                if isinstance(exc, TimeoutError):
                    raise
            raise

    verify()
    state = remote('status')
    if state.get('state') == 'absent':
        info = call(target, 'probe')
        if not info.get('ready') or info.get('base') != target.base_sha:
            raise ValueError('节点已忙或底模发生变化，未传输素材')
        verify()
        with bundle.open('rb') as fp:
            state = remote('start', src=fp)
    failures = 0
    while state.get('state') in ('training', 'render'):
        progress(state.get('percent', 0))
        time.sleep(4)
        verify()
        try:
            state = remote('status')
            failures = 0
        except ValueError:
            failures += 1
            if failures >= 3:
                raise
    if state.get('state') != 'done':
        raise ValueError('云端作业中断或未完成，已保留原实验，请核查节点日志')
    verify()
    # A pre-fetched result (e.g. after a rollout) is usable only if the SSH peer
    # still certifies this exact archive. Never accept a path from a browser.
    staging = config.DB_PATH.parent / 'training-incoming' / (token + '.zip')
    if staging.is_file() and not staging.is_symlink():
        shutil.copyfile(staging, destination)
    else:
        with destination.open('xb') as fp:
            remote('fetch', dest=fp)
    verify()
    return state.get('sha256')
