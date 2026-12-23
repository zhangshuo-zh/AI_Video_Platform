"""Real Worker with a fake SSH transport. No external files or network."""
import json
import zipfile

import pytest

import jobfiles
import worker
from repositories.jobs import jobs
from services.training_pkg import cloud_ssh, lora_audit as audit, strength_grid as grid, strength_review as review
from test_training_cloud import node as node, response, sweep as sweep, training as training


def trial(bad=None):
    rows = [dict(view=v, dimensions=dict.fromkeys(audit.FIELDS, 'match'), train_mae=15,
                 other_mae=9, pair_mae=12) for v in audit.VIEWS]
    if bad:
        i, key = bad
        rows[i]['dimensions'][key] = 'uncertain'
    return dict(rows=rows, flags=audit.flags(rows, True), model='local', version=1)


def test_worst_seed_drives_recommendations_and_stable_view_override():
    def score(pct, issue=None, gaps=(11, 12, 13)):
        return review.summarize(pct, [trial(), trial(issue)], gaps, True)

    weak = score(50, (1, 'prop'))
    mid = score(65)
    strong = score(80, (2, 'hair'))
    decision = review.advise([weak, mid, strong])
    assert decision['recommended'] == 65
    assert decision['views'] == [50, 65, 50]
    assert review.advise([score(p) for p in grid.LEVELS])['recommended'] == 50
    assert weak['required'] == 29 and weak['views'][1]['missing'] == ['prop']
    assert strong['views'][2]['missing'] == ['hair']
    dup = score(65, gaps=(20, 4, 10))
    assert dup['views'][1]['similar']
    assert review.advise([weak, dup, strong])['recommended'] is None
    with pytest.raises(ValueError):
        review.advise([weak, strong])


def test_grid_preserves_original_seed_and_names():
    cases = grid.manifest(42, True)
    assert len(cases) == len(set(cases)) == 42
    assert cases[:6] == [(f'base-{i}.png', s) for i, s in enumerate([43, 44, 45, 1043, 1044, 1045])]
    assert cases[6] == ('200-w50-0.png', 43) and cases[-1] == ('300-5.png', 1045)
    assert set(grid.manifest(42, False)) - set(cases) == {(f'100-{i}.png', 43+i) for i in range(3)}


def test_adaptive_roundtrip_and_review_lock(sweep, monkeypatch, as_role):
    t = sweep
    calls = []

    def fake(node, token, signature, bundle, dest, *args):
        with zipfile.ZipFile(bundle) as archive:
            request = json.loads(archive.read('request.json'))
            assert request['version'] == 2 and request['strengths'] == [50, 65, 80]
            assert request['marks'] == [200, 300] and request['options'][-1] == '200'
            assert [v['6']['inputs']['seed'] for v in request['probes']] == grid.seeds(42, True)
            assert [v['3']['inputs']['text'] for v in request['probes']] == ['front', 'side', 'smile'] * 2
            assert not any('hold' in name for name in archive.namelist())
        calls.append(token)
        return response(node, signature, dest, adaptive=True)

    monkeypatch.setattr(cloud_ssh, 'retrieve', fake)
    with as_role('admin') as c:
        t.request.update(adaptive=True)
        assert c.post(t.api+'/check', json=t.request).status_code == 409
        t.request['plan']['save_every'] = 200
        proof = c.post(t.api+'/check', json=t.request).json()
        t.request.update(confirm=proof['confirm'])
        assert c.post(t.api, json=dict(t.request, adaptive=False)).status_code == 409
        key = c.post(t.api, json=t.request).json()['id']
        assert worker.run_once() == key
        assert len(json.loads(jobs.get(key)['result_paths_json'])) == 44
        ids = [worker.run_once() for _ in range(2)]
        assert worker.run_once() is None and len(calls) == 1
        task = c.get(t.api).json()['tasks'][0]
        assert [p['steps'] for p in task['points']] == [200, 300]
        for point, cid in zip(task['points'], ids, strict=True):
            assert jobs.get(cid)['status'] == 'succeeded', jobs.get(cid)['error_message']
            comparison = point['comparison']
            assert not comparison['eligible']
            result = comparison['audit']['grid']
            assert result['recommended'] is result['inspect'] is None
            assert result['views'] == [None] * 3
            assert [r['pct'] for r in result['levels']] == [50, 65, 80]
            for r in result['levels']:
                assert r['uncertain'] == r['total'] == 30
                for group, run in enumerate(r['trials']):
                    for i, (before, after) in enumerate(run['indices']):
                        paths = json.loads(jobs.get(key)['result_paths_json'])
                        assert paths[before].endswith('/' + grid.name(0, 0, group*3+i))
                        assert paths[after].endswith('/' + grid.name(point['steps'], r['pct'], group*3+i))
        url = f'{t.api}/{key}/approve/{ids[0]}?step=200'
        assert c.post(url+'&tier=release').status_code == 409
        assert c.post(url).status_code == 200
        again = f'{t.api}/{key}/compare?step=200'
        assert c.post(again, json=dict(t.request['review'], require_prop=False)).status_code == 409
        (jobfiles.job_dir(key) / 'outputs' / '200-w50-4.png').write_bytes(b'changed')
        repeat = c.post(again).json()['id']
        assert worker.run_once() == repeat and jobs.get(repeat)['status'] == 'failed'
        assert len(calls) == 1


def test_two_seed_release_rechecks_parent_and_never_substitutes_level(sweep, monkeypatch, as_role):
    t = sweep
    t.request.update(adaptive=True)
    t.request['plan']['save_every'] = 200
    monkeypatch.setattr(cloud_ssh, 'retrieve', lambda node, token, sig, inp, dest, *args:
                        response(node, sig, dest, adaptive=True))
    monkeypatch.setattr(audit, 'inspect_pair', lambda *args: dict.fromkeys(audit.FIELDS, 'match'))
    with as_role('admin') as c:
        proof = c.post(t.api+'/check', json=t.request).json()
        assert proof['images'] == 42
        t.request['confirm'] = proof['confirm']
        key = c.post(t.api, json=t.request).json()['id']
        assert worker.run_once() == key
        first, last = worker.run_once(), worker.run_once()
        task = c.get(t.api).json()['tasks'][0]
        assert task['strength_pick'] == dict(steps=200, pct=50, stable=True)
        for step, jid in [(200, first), (0, last)]:
            url = f'{t.api}/{key}/approve/{jid}?step={step}'
            assert c.post(url).status_code == 200
            if step:
                (jobfiles.job_dir(key)/'outputs'/'200-4.png').write_bytes(b'seed B changed')
            assert c.post(url+'&tier=release').status_code == (409 if step else 200)
