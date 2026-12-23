"""Supplements never update an asset gallery or bypass a human decision."""
import io
import json

from PIL import Image

import config
import worker
from db import get_conn
from repositories.jobs import jobs
from services.training_pkg import local_render, sample_fill, sample_review, sample_slots, training_images
from tests.test_training_storage import training as training


def batch(t, *slots):
    return dict(dataset=dict(samples=t.plan['samples']), anchor=t.plan['samples'][0]['ref'],
                slots=list(slots or ['left']), seed=123)


def upload(c, t, spec, color='red'):
    buf = io.BytesIO()
    Image.new('RGB', (320, 256), color).save(buf, 'PNG')
    return c.post(t.api + '/supplements/import', files={'file': ('ignore.png', buf.getvalue())},
                  data={'spec': json.dumps(spec)})


def decide(c, t, row, **extra):
    payload = dict(action='approve', proof=row['proof'], checked=list(sample_review.DIMENSIONS))
    payload.update(extra)
    return c.post(t.api + '/supplements/' + str(row['id']) + '/review', json=payload)


def test_gap_targets_merge_emotions_and_ignore_holdouts():
    def tags(view, frame, expression, holdout=False):
        return dict(holdout=holdout, tags=dict(view=view, frame=frame, expression=expression, prop='完整'))
    rows = [tags('正面', '全身', '平静'), tags('背面', '全身', '不可见'),
            tags('右侧', '全身', '平静', True), tags('正面', '近景', '微笑', True),
            tags('正面', '近景', '委屈', True)]
    result = sample_slots.suggest(rows, True)
    assert [r['slot'] for r in result] == ['left', 'right', 'oblique_left', 'oblique_right', 'smile', 'waist', 'grip']
    assert [r['tags']['expression'] for r in result[2:4]] == ['微笑', '委屈']
    assert result[4]['tags'] == {'frame': '近景', 'expression': '微笑'}
    assert len(sample_slots.suggest(rows, False)) == 5
    assert 'smile' not in {r['slot'] for r in sample_slots.suggest([*rows, tags('左斜侧', '近景', '微笑')], True)}
    assert not sample_slots.suggest(rows[2:], True)


def test_correction_scope_approval_and_retirement(training, as_role, fresh_project):
    t = training
    other = fresh_project()
    with as_role('admin') as c:
        spec = batch(t, 'correct')
        assert upload(c, t, spec).status_code == 201
        assert upload(c, t, spec, 'blue').status_code == 409
        assert upload(c, t, batch(t, 'right'), 'yellow').status_code == 409
        d = c.get(t.api).json()
        row = d['supplements'][0]
        assert not any(r['ref'] == row['ref'] for r in d['assets'])
        assert c.get('/files/' + row['ref']).status_code == 200
        wrong = dict(t.plan['samples'][0], ref=row['ref'])
        assert c.post(t.api+'/diagnose', json=dict(samples=[wrong])).status_code == 409
        assert decide(c, t, row, checked=[]).status_code == 409
        assert decide(c, t, row, proof='a'*64).status_code == 409
        assert c.post(f"/api/workbench/{other}/training/supplements/{row['id']}/review",
                      json=dict(action='reject', note='x')).status_code == 409
        assert decide(c, t, row).status_code == 200
        assert decide(c, t, row).status_code == 409
        assets = c.get(t.api).json()['assets']
        assert {r['ref'] for r in assets} == {row['ref'], t.plan['samples'][1]['ref']}
        assert c.post(t.api+'/check', json=t.plan).status_code == 409
        assert c.post(t.api+'/check', json=dict(t.plan, samples=assets)).status_code == 200
        assert (config.FILES_DIR / spec['anchor']).exists()
        Image.new('RGB', (256, 256), 'orange').save(config.FILES_DIR / row['ref'])
        assert c.post(t.api+'/check', json=dict(t.plan, samples=assets)).status_code == 409


def test_supplement_no_cross_split_or_reference_drift(training, as_role):
    t = training
    with as_role('admin') as c:
        spec = batch(t)
        spec['dataset']['samples'] = [dict(x, holdout=i == 0) for i, x in enumerate(t.plan['samples'])]
        assert upload(c, t, spec).status_code == 409
        assert upload(c, t, batch(t, 'correct', 'right')).status_code == 409
        assert upload(c, t, batch(t)).status_code == 201
        row = c.get(t.api).json()['supplements'][0]
        assert decide(c, t, row).status_code == 200
        candidate = dict(t.plan['samples'][0], ref=row['ref'])
        held = spec['dataset']['samples'][0]
        assert c.post(t.api+'/diagnose', json=dict(samples=[candidate, held])).status_code == 409
        assert c.post(t.api+'/diagnose', json=dict(samples=[dict(candidate, holdout=True)])).status_code == 409
        assert upload(c, t, batch(t, 'right'), 'green').status_code == 201
        another = c.get(t.api).json()['supplements'][0]
        Image.new('RGB', (256, 256), 'black').save(config.FILES_DIR / spec['anchor'])
        assert decide(c, t, another).status_code == 409
        assert decide(c, t, another, action='reject', note='参考变化').status_code == 200


def test_visual_dissent_and_rejection(training, as_role, monkeypatch):
    t = training
    with as_role('admin') as c:
        assert upload(c, t, batch(t)).status_code == 201
        row = c.get(t.api).json()['supplements'][0]
        monkeypatch.setattr(training_images, 'resolve', lambda k: ('loopback', 'mock'))
        monkeypatch.setattr(training_images, 'recognize', lambda *args: dict.fromkeys(sample_review.DIMENSIONS, 'uncertain'))
        check = t.api + f"/supplements/{row['id']}/inspect"
        assert c.post(check, json=dict(model='d'*64, proof=row['proof'])).status_code == 200
        assert decide(c, t, row).status_code == 409
        assert decide(c, t, row, action='reject').status_code == 409
        assert decide(c, t, row, action='reject', note='佩剑错位').status_code == 200
        assert len(c.get(t.api).json()['assets']) == 2
        assert upload(c, t, batch(t), 'blue').status_code == 201


def test_supplement_worker_queue_and_proof(training, as_role, monkeypatch):
    t = training
    monkeypatch.setattr(local_render, 'endpoint', lambda: 'http://127.0.0.1:1')
    generate = sample_fill.generate

    def simulated(job, folder, run):
        def render(argv):
            spec = json.loads((folder / argv[-1]).read_text())
            nodes = spec['workflow']
            assert nodes['9']['class_type'] == 'LoadImage'
            assert nodes['5']['class_type'] == 'VAEEncode'
            assert spec['init_image'] == str(folder / 'anchor.png')
            assert 'facing left' in nodes['3']['inputs']['text']
            Image.new('RGB', (320, 320), 'pink').save(spec['output'])
        return generate(job, folder, render)

    monkeypatch.setattr(sample_fill, 'generate', simulated)
    with as_role('admin') as c:
        api = t.api + '/supplements'
        result = c.post(api, json=batch(t, 'left', 'right'))
        assert result.status_code == 202, result.text
        a, b = result.json()['jobs']
        assert c.post(api, json=batch(t, 'left', 'grip')).status_code == 409
        assert worker.run_once() == a
        assert jobs.get(a)['status'] == 'succeeded', dict(jobs.get(a))
        rows = {r['job']: r for r in c.get(t.api).json()['supplements']}
        assert rows[a]['proof'] and decide(c, t, rows[a]).status_code == 200
        assert decide(c, t, rows[b]).status_code == 409
        (t.folder / 'noobaiXLNAIXL_epsilonPred11Version.safetensors').write_bytes(b'changed')
        assert worker.run_once() == b and jobs.get(b)['status'] == 'failed'
        assert c.post(f'/api/jobs/{b}/retry').status_code == 409
        assert decide(c, t, rows[b], action='reject', note='底模变化').status_code == 200


def test_batch_requires_side_check_and_rejects_forged_diagnosis(training, as_role):
    t = training
    aid = t.plan['samples'][0]['asset']
    with get_conn() as c:
        c.execute('UPDATE asset SET appearance_attrs=? WHERE id=?', (json.dumps(dict(accessories='右腰挂剑')), aid))
    with as_role('admin') as c:
        spec = batch(t)
        assert upload(c, t, spec).status_code == 409
        spec.update(sides_checked=True)
        assert upload(c, t, dict(spec, slots=['unknown'])).status_code == 409
        assert upload(c, t, spec).status_code == 201
        path = config.FILES_DIR / spec['anchor']
        assert c.post(t.api+'/supplements/import', files={'file': ('evil.webp', path.read_bytes())},
                      data={'spec': json.dumps(dict(spec, slots=['right']))}).status_code == 409


def test_two_stage_lineage_and_delete(training, as_role):
    from services.asset_media import delete_asset

    t = training
    with as_role('admin') as c:
        spec = batch(t, 'correct')
        spec['companion'] = t.plan['samples'][1]['ref']
        assert upload(c, t, spec).status_code == 201
        first = c.get(t.api).json()['supplements'][0]
        assert decide(c, t, first).status_code == 200
        assets = c.get(t.api).json()['assets']
        spec = dict(batch(t), anchor=first['ref'], dataset=dict(samples=assets))
        assert upload(c, t, spec, 'navy').status_code == 201
        second = c.get(t.api).json()['supplements'][0]
        assert decide(c, t, second).status_code == 200
        samples = [dict(assets[0], holdout=True), dict(assets[1], ref=second['ref'])]
        result = c.post(t.api+'/diagnose', json=dict(samples=samples))
        assert result.status_code == 409 and '参考来源' in result.text
        delete_asset(first['asset'], [])
        assert not c.get(t.api).json()['supplements']
        assert all(not (config.FILES_DIR / row['ref']).exists() for row in (first, second))


def test_supplement_approval_requires_unchanged_character(training, as_role):
    t = training
    with as_role('admin') as c:
        assert upload(c, t, batch(t)).status_code == 201
        row = c.get(t.api).json()['supplements'][0]
        with get_conn() as conn:
            conn.execute("UPDATE asset SET consistency_prompt_en='new design' WHERE id=?", (row['asset'],))
        assert decide(c, t, row).status_code == 409
        assert decide(c, t, row, action='reject', note='新设定').status_code == 200


def test_blind_profile_check_blocks_false_clearance(training, as_role, monkeypatch):
    t = training
    with as_role('admin') as c:
        assert upload(c, t, batch(t, 'right')).status_code == 201
        row = c.get(t.api).json()['supplements'][0]
        monkeypatch.setattr(training_images, 'resolve', lambda k: ('loopback', 'mock'))
        inputs = []

        def infer(address, images, instruction, fields, deadline):
            inputs.append(images)
            if len(images) == 2:
                return dict.fromkeys(sample_review.DIMENSIONS, 'match')
            return dict(view='front')

        monkeypatch.setattr(training_images, 'recognize', infer)
        check = t.api + f"/supplements/{row['id']}/inspect"
        report = c.post(check, json=dict(model='d'*64, proof=row['proof'])).json()
        assert len(inputs) == 2 and inputs[1] == [inputs[0][1]]
        assert report['profile']['view'] == 'front' and report['dimensions']['pose'] != 'match'
        assert decide(c, t, row).status_code == 409
        assert decide(c, t, row, action='reject', note='仍是正面').status_code == 200


def test_blind_profile_conflicts_never_auto_correct(monkeypatch):
    from services.training_pkg import dataset_labels
    for view, expected in [('front', 'mismatch'), ('left', 'uncertain'), ('unknown', 'uncertain'), ('right', 'match')]:
        monkeypatch.setattr(training_images, 'recognize', lambda *args, v=view: dict(view=v))
        verdict, evidence = dataset_labels.check_profile(('local', 'test'), 'pixels', 'right', 100)
        assert verdict == expected and evidence['view'] == view
