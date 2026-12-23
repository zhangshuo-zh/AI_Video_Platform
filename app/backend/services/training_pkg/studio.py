"""Project-scoped recipes, step-specific evidence, and measured training resources."""
import json
import platform
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import jobfiles
from production_pkg.stats import _machine_total_gb
from repositories import training_storage as repo
from . import checkpoints, local_render, lora_audit as audit, lora_training as train


class Reserve(train.Sample):
    view: Literal['正面', '侧身', '表情']


class Dataset(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan: train.Plan
    holdouts: list[Reserve] = Field(default_factory=list, max_length=3)
    require_prop: bool = True


def save(project, user, recipe):
    if any(s.crop for s in recipe.plan.samples):
        raise ValueError('当前选图界面只支持整张图片')
    if len({h.view for h in recipe.holdouts}) != len(recipe.holdouts):
        raise ValueError('每个角度只能留出一张')
    origins: set[str] = set()
    train.frames(project, recipe.plan, origins=origins)
    if recipe.holdouts:
        approved = train.inventory(project)[1]
        if any(s.ref in approved for s in recipe.holdouts):
            raise ValueError('补图不能用作留出图')
        held = train.frames(project, recipe.plan.model_copy(update={'samples': recipe.holdouts}))
        if set(held) & origins:
            raise ValueError('留出图与训练图同源')
    return repo.save_dataset(project, user, recipe.model_dump_json())


@lru_cache(maxsize=64)
def _peak(path: Path, size: int, modified: int):
    """The local Apple wrapper records overlapping counters, never add them."""
    high = 0
    with path.open('rb') as stream:
        for line in stream:
            reading = json.loads(line)
            n = reading.get('mps_driver')
            if isinstance(n, int) and 0 < n < 2**50:
                high = max(high, n)
    return high if high and reading.get('exit') == 'done' else None


def mps_peak(jid: int):
    # The exact metrics basename comes from this job's log, never scan unrelated runs.
    try:
        log = jobfiles.JOBS_DIR / str(jid) / 'logs' / 'run.log'
        with log.open('rb') as f:
            match = re.search(rb'metrics (' + str(jid).encode() + rb'-\d{8}-\d{6}-\d+\.jsonl)\b', f.read(16384))
        if match:
            folder = train.runtime()[0].parent / 'metrics'
            path = folder / match[1].decode()
            if not folder.is_symlink() and not path.is_symlink() and path.is_file():
                stat = path.stat()
                if 0 < stat.st_size <= 16 * 1024**2:
                    return _peak(path, stat.st_size, stat.st_mtime_ns)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _comparison(row):
    if not row:
        return None
    item = dict(row)
    item.pop('source_version')
    report = json.loads(item.pop('audit') or 'null')
    spec = json.loads(item.pop('spec') or 'null')
    if spec:
        review = audit.Review.model_validate(spec['spec'])
        item.update(audit=report, scores=audit.scorecard(report, review.require_prop), samples=spec['spec']['samples'], require_prop=review.require_prop,
                    eligible=audit.eligible(report, review))
    return item


def overview(project):
    from .cloud_ssh import node

    result = train.dashboard(project)
    target = node()
    result['cloud'] = dict(profile=target.profile, hourly_micros=target.hourly_micros) if target else None
    tasks = result['tasks']
    versions = {}
    result['subjects'] = repo.subjects(project)
    result['host'] = dict(memory_gib=_machine_total_gb() or None, arch=platform.machine(),
                          os=platform.system())
    result['bases_files'] = train.BASES
    result['local_nodes'] = [dict(id=n['id'], display_name=n['display_name']) for n in local_render.local_nodes()]
    for t in tasks:
        meter = json.loads(t.pop('resources_json') or '{}')
        plan = json.loads(t.pop('recipe') or 'null')
        t.update(plan=plan, cloud_run=meter.get('cloud_run'), points=[], approved=None, tier=None, release_job_id=None,
                 comparison=None, rss_kb=meter.get('child_peak_rss_sampled_kb'),
                 mps_bytes=meter.get('mps_driver_peak_bytes'))
        if t['status'] != 'succeeded':
            continue
        if not t['mps_bytes']:
            t['mps_bytes'] = mps_peak(t['id'])
        for step in [*checkpoints.intervals((plan or {}).get('steps', 1), (plan or {}).get('save_every', 0)), 0]:
            digest = meter.get('checkpoints', {}).get(str(step)) if step else meter.get('lora_sha256')
            if digest:
                versions[t['id'], step] = checkpoints.source(t['id'], digest, step)
    reviews, records = repo.evidence(project, [t['id'] for t in tasks], list(versions.values()))
    by_id = {t["id"]: t for t in tasks}
    for (jid, step), key in versions.items():
        review = reviews.get((jid, step), {})
        record = _comparison(records.get(key))
        t = by_id[jid]
        info = dict(comparison=record, approved=review.get('name'), tier=review.get('tier'),
                    release_job_id=review.get('release_job_id'))
        steps = step or (t['plan'] or {}).get('steps')
        timing = next((row for row in (t['cloud_run'] or {}).get('train', {}).get('rows', [])
                       if row['step'] == steps), None)
        t['points'].append(dict(step=step, steps=steps, timing=timing, **info))
        if not step:  # legacy clients refer to the final checkpoint at the top level
            t.update(info)
    from .strength_review import rank
    for t in tasks:
        if not (t.get('cloud_run') or {}).get('adaptive'):
            continue
        choices = [(p['steps'], (p.get('comparison') or {}).get('audit') or {}) for p in t['points']]
        if len(choices) == 2 and all(c.get('grid') for _, c in choices):
            step, level = max(((step, r) for step, c in choices for r in c['grid']['levels']),
                              key=lambda option: (rank(option[1]), -option[0]))
            if level['required']:
                t['strength_pick'] = dict(steps=step, pct=level['pct'], stable=not level['risks'])
    return result
