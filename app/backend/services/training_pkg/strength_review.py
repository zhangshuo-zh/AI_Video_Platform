"""Rank only comparable probes. A passing pose cannot offset a failing hair or prop check."""
import hashlib
import json

import jobfiles
import managed_storage as fs
from repositories.jobs import jobs
from . import lora_audit as audit, strength_grid as grid
from .training_images import distance, thumbnail


def summarize(pct, trials, gaps, require_prop):
    scores = [audit.scorecard(t, require_prop) for t in trials]
    risks = list(dict.fromkeys(reason for t in trials for reason in t['flags']))
    views = []
    for i, view in enumerate(audit.VIEWS):
        rows = [t['rows'][i] for t in trials]
        missing = [k for k in audit.required_fields(i, require_prop)
                   if any(r['dimensions'][k] != 'match' for r in rows)]
        if gaps[i] <= 4:
            risks.append(view + '换种子画面雷同')
        similar = gaps[i] <= 4 or any(r['train_mae'] <= 4 or r['pair_mae'] <= 1
                                     or r['other_mae'] <= 4 for r in rows)
        views.append(dict(view=view, missing=missing, gap=gaps[i], similar=similar,
                          stable=not missing and not similar,
                          identity=sum(r['dimensions'][k] == 'match' for r in rows for k in audit.IDENTITY)))
    return dict(pct=pct, trials=trials, views=views, risks=risks,
                worst=min(s['required']['match'] for s in scores),
                nearest=min(s['nearest'] for s in scores),
                separation=min(s['separation'] for s in scores),
                effect=min(s['effect'] for s in scores),
                required=sum(s['required']['match'] for s in scores),
                total=sum(s['required']['total'] for s in scores),
                identity=sum(s['identity']['match'] for s in scores),
                uncertain=sum(s['required']['uncertain'] for s in scores))


def rank(row):
    return (not row['risks'], sum(v['stable'] for v in row['views']), row['worst'],
            row['required'], row['identity'], -row['uncertain'], -row['pct'])


def advise(rows):
    if [r['pct'] for r in rows] != list(grid.LEVELS):
        raise ValueError('缺少强度对照')
    best = max(rows, key=rank)
    picks = []
    for i in range(grid.VIEWS):
        valid = [r for r in rows if r['views'][i]['stable']]
        choice = max(valid, key=lambda r: (r['views'][i]['identity'], -r['pct']), default=None)
        picks.append(choice['pct'] if choice else None)
    return dict(levels=rows, views=picks, recommended=None if best['risks'] else best['pct'],
                inspect=best['pct'] if any(r['required'] for r in rows) else None)


def evaluate(folder, mark, seed, spec, check, progress):
    review = audit.Review.model_validate(spec['spec'])
    address = audit.resolve(review.model)
    root = folder / 'strength'
    sources = sorted(folder.glob('[0-9][0-9][0-9].png'))
    refs = [folder / 'heldout' / f'{i:03}.png' for i in range(grid.VIEWS)]
    seeds = grid.seeds(seed, True)
    indices = {name: i + len(grid.steps(True)) for i, (name, _) in enumerate(grid.manifest(seed, True))}
    rows: list[dict] = []
    for pct in grid.LEVELS:
        trials = []
        for group in range(len(grid.OFFSETS)):
            start = group * grid.VIEWS
            keys = [(grid.name(0, 0, i), grid.name(mark, pct, i)) for i in range(start, start + grid.VIEWS)]
            trial = audit.evaluate(address, sources, refs, [(root / a, root / b) for a, b in keys],
                                   review.require_prop, check)
            trial.update(seeds=seeds[start:start + grid.VIEWS], indices=[[indices[a], indices[b]] for a, b in keys])
            trials.append(trial)
            progress((len(rows) * len(grid.OFFSETS) + group + 1) * grid.VIEWS)
        gaps = [distance(thumbnail(root / grid.name(mark, pct, i), 64),
                         thumbnail(root / grid.name(mark, pct, i + grid.VIEWS), 64)) for i in range(grid.VIEWS)]
        rows.append(summarize(pct, trials, gaps, review.require_prop))
    # Keep existing A/B previews pinned to 0.80 and the original three seeds.
    primary = rows[-1]['trials'][0]
    return dict(primary, grid=advise(rows), flags=rows[-1]['risks'])


def review(job, folder, spec, check, progress):
    data = json.loads(job['params_json'])
    parent = jobs.get(data['training_job_id'])
    if parent is None:
        raise ValueError('找不到原训练任务')
    seed = json.loads(parent['params_json'])['plan']['seed']
    return evaluate(folder, data['step'] or 300, seed, spec, check, progress)


def verify_release(jid, frozen, evidence, spec, step):
    report = evidence.get('audit') or {}
    levels = report.get('grid', {}).get('levels', [])
    review = audit.Review.model_validate(spec['spec'])
    if (spec != frozen['cloud']['audit'] or [r['pct'] for r in levels] != list(grid.LEVELS)
            or levels[-1]['risks'] or len(levels[-1]['trials']) != len(grid.OFFSETS)
            or [s for t in levels[-1]['trials'] for s in t['seeds']] != grid.seeds(frozen['plan']['seed'], True)
            or report['rows'] != levels[-1]['trials'][0]['rows']
            or not all(audit.eligible(t, review) for t in levels[-1]['trials'])):
        raise ValueError('默认强度的双种子证据不足，仅可试验')
    parent = jobs.get(jid)
    if parent is None:
        raise ValueError('原训练任务已移除')
    receipt = json.loads(parent['resources_json'])['cloud_run']
    for mark in (0, step or 300):
        for i in range(grid.VIEWS * len(grid.OFFSETS)):
            name = grid.name(mark, 80, i)
            with fs.locked(jobfiles.JOBS_DIR, f'{jid}/outputs/{name}', exclusive=False) as (_, fp, verify):
                if hashlib.file_digest(fp, 'sha256').hexdigest() != receipt['hashes'][name]:
                    raise ValueError('强度验证原图发生变化')
                verify()
