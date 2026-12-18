"""Paired identity controls, provenance, queue boundaries and actual upload preparation."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import config
import engine_http_run as http
import worker
from db import get_conn
from repositories import training_supplements as repo
from repositories.jobs import jobs
from services.training_pkg import identity_control as ip, identity_refs, local_render, lora_training as train, pose_control, sample_fill
from tests.test_training_pose import prepared as prepared, submit
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch, decide, upload


@pytest.fixture
def ready(prepared, monkeypatch):
    t = prepared
    for key in ('CLIP_VISION', 'IPADAPTER'):
        monkeypatch.setenv('FASTVIDEO_' + key + '_DIR', str(t.folder))
    for name in (ip.VISION, ip.PLUS, ip.FACE):
        (t.folder / name).write_bytes(b'isolated-only')
    t.aid = t.plan['samples'][0]['asset']
    t.face, t.detail = [r['ref'] for r in t.plan['samples']]
    t.spec = dict(batch(t), pose='depth', identity=dict(mode='portrait', portrait=t.face, detail=t.detail))
    return t


def nodes(graph, kind):
    return [n['inputs'] for n in graph.values() if n['class_type'] == kind]


@pytest.mark.parametrize('mode,dual,adapter', [('soft', False, None), ('face', False, None), ('face', True, 'official.safetensors'),
                                                ('portrait', True, 'official.safetensors'), ('portrait', False, None)])
def test_identity_does_not_change_pose_text_or_seed(mode, dual, adapter):
    plan = SimpleNamespace(base='noobai-xl', seed=12, resolution=768, samples=[SimpleNamespace(caption='person')])
    g = local_render.graph(plan, adapter)
    pose_control.apply(g, 'combined', {'depth': 'd.png', 'openpose': 'p.png'})
    before = g['6']['inputs'].copy()
    ip.apply(g, mode, dict(portrait='f.png', **({'detail': 'w.png'} if dual else {})))
    sampler = g['6']['inputs']
    assert dict(sampler, model=before['model']) == before
    assert g['5']['class_type'] == 'EmptyLatentImage' and g['5']['inputs']['width'] == 576
    assert len(nodes(g, 'CLIPVisionLoader')) == 1 and len(nodes(g, 'ControlNetApplyAdvanced')) == 2
    assert len(nodes(g, 'IPAdapterModelLoader')) == (2 if dual and mode == 'face' else 1)
    head, *extra = nodes(g, 'IPAdapterAdvanced')
    assert head['model'] == before['model'] and head['weight'] == (.25 if mode == 'soft' else .65)
    assert g[head['ipadapter'][0]]['inputs']['ipadapter_file'] == (ip.FACE if mode == 'face' else ip.PLUS)
    assert g[sampler['model'][0]]['inputs'] == (extra[0] if dual else head)
    assert nodes(g, 'MaskComposite')[0]['y'] == 0
    if dual:
        assert extra[0]['attn_mask'] != head['attn_mask'] and extra[0]['weight'] == .6
        assert g[extra[0]['model'][0]]['inputs'] == head
    local_render.use_reference(g, 'forbidden.png', .82)
    with pytest.raises(ValueError):
        ip.apply(g, mode, dict(portrait='f.png'))


def test_comparison_grid_is_paired_and_isolated(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / 'tools'))
    from training_identity_grid import ARMS, paired
    args = ('noobai-xl', 'pilot.safetensors', 'facing {side}', [7, 8])
    rows = list(paired(*args, 'smile.png', 'waist.png'))
    assert len({r['key'] for r in rows}) == 20
    for offset in range(0, 20, 5):
        block = rows[offset:offset+5]
        assert [r['mode'] for r in block] == list(ARMS)
        baseline = block[0]['workflow']
        assert all(r['workflow']['3'] == baseline['3'] and
                   r['workflow']['6']['inputs']['seed'] == block[0]['seed'] for r in block)
        assert not nodes(baseline, 'IPAdapterAdvanced')
        assert not nodes(block[1]['workflow'], 'MaskComposite')
        assert len(nodes(block[3]['workflow'], 'MaskComposite')) == 2
    soft = list(paired(*args, 'smile.png', 'waist.png', include_soft=True))
    assert len(soft) == 24 and nodes(soft[5]['workflow'], 'IPAdapterAdvanced')[0]['weight'] == .25
    for name in ('../outside.png', 'waist.png', 'depth-left.png'):
        with pytest.raises(ValueError):
            list(paired(*args, name, 'waist.png'))


def test_identity_requires_pose_nonheld_independent_sources_and_weights(ready, as_role):
    t = ready
    with as_role('admin') as c:
        api = t.api + '/supplements'
        spec = dict(t.spec, pose='openpose')
        assert c.post(api, json=dict(spec, pose='none')).status_code == 409
        assert upload(c, t, spec).status_code == 409
        for patch in [dict(detail=t.face), dict(portrait='foreign.png'), dict(lora_job_id=999)]:
            assert c.post(api, json=dict(spec, identity=dict(spec['identity'], **patch))).status_code == 409
        for patch in [dict(mode='global'), dict(file='/tmp/x'), dict(lora_job_id=True)]:
            assert c.post(api, json=dict(spec, identity=dict(spec['identity'], **patch))).status_code == 422
        samples = t.plan['samples']
        for patch in [dict(holdout=True), dict(crop=[0, 0, 256, 256])]:
            test = dict(spec, dataset=dict(samples=[samples[0], dict(samples[1], **patch)]))
            assert c.post(api, json=test).status_code == 409
        (t.folder / ip.PLUS).unlink()
        missing = submit(c, t, t.spec)
        assert missing.status_code == 409 and ip.PLUS in missing.text
        assert not repo.rows(t.project) and not list((config.FILES_DIR / str(t.plan['samples'][0]['asset'])).glob('training-*.png'))
        info = c.post(t.api + '/diagnose', json=spec['dataset']).json()['identity_control']
        assert not info['files']['portrait']['present'] and info['files']['face']['present']
        face = dict(mode='face', portrait=t.face)
        assert c.post(api, json=dict(spec, identity=face)).status_code == 202


@pytest.mark.parametrize('change', ['vision', 'plus', 'reference'])
def test_worker_refuses_drift_before_render(ready, as_role, change, monkeypatch):
    t = ready
    monkeypatch.setattr(local_render, 'render', lambda *a, **kw: pytest.fail('unexpected render'))
    with as_role('admin') as c:
        jid = submit(c, t, t.spec).json()['jobs'][0]
        if change == 'reference':
            Image.new('RGB', (256, 256), 'red').save(config.FILES_DIR / t.detail)
        else:
            (t.folder / (ip.VISION if change == 'vision' else ip.PLUS)).write_bytes(b'changed')
        assert worker.run_once() == jid and jobs.get(jid)['status'] == 'failed'


def test_worker_two_refs_depth_and_no_initial_image(ready, as_role, monkeypatch):
    t = ready
    real = sample_fill.generate

    def simulated(job, folder, run):
        def render(argv):
            req = json.loads(Path(argv[-1]).read_text())
            assert 'init_image' not in req and not (folder / 'anchor.png').exists()
            assert set(req['control_images']) == {'depth', 'portrait', 'detail'}
            graph = req['workflow']
            http._upload_controls(req, graph, req['endpoint'], Path(req['receipt']), {}, 20)
            assert sorted(r['image'] for r in nodes(graph, 'LoadImage')) == [
                'control-depth.png', 'control-detail.png', 'control-portrait.png']
            assert not nodes(graph, 'LoraLoader') and not nodes(graph, 'VAEEncode')
            Image.new('RGB', pose_control.SIZE, 'red').save(req['output'])
        return real(job, folder, render)

    monkeypatch.setattr(sample_fill, 'generate', simulated)
    monkeypatch.setattr(http, '_comfyui_upload_image', lambda addr, path, *args: path.name)
    with as_role('admin') as c:
        jid = submit(c, t, t.spec).json()['jobs'][0]
        assert worker.run_once() == jid and jobs.get(jid)['status'] == 'succeeded'
        row = c.get(t.api).json()['supplements'][0]
        assert row['status'] == 'pending' and row['identity'] == dict(t.spec['identity'], adapter=None)
        assert decide(c, t, row, checked=['identity']).status_code == 409
        assert decide(c, t, row).status_code == 200
        assert len(repo.rows(t.project)[0]['spec']['parents']) == 2


def test_lora_project_character_base_tier_holdout_and_digest(ready, as_role, monkeypatch):
    t = ready
    with as_role('admin') as c:
        jid = c.post(t.api, json=t.plan).json()['id']
        assert worker.run_once() == jid
        job, path, digest = train.candidate(t.project, jid)
        name = f'rain-{jid}-{digest[:10]}.safetensors'
        shutil.copyfile(path, t.folder / name)
        with get_conn() as conn:
            conn.execute('INSERT INTO training_review(job_id,digest,name,actor,comparison_job_id) VALUES(?,?,?,?,?)',
                         (jid, digest, name, job['created_by'], jid))
        spec = dict(t.spec, identity=dict(mode='face', portrait=t.face, lora_job_id=jid))
        assert not identity_refs.availability(t.project, t.aid)['adapters']
        assert submit(c, t, spec).status_code == 409
        with get_conn() as conn:
            conn.execute("UPDATE training_review SET tier='release' WHERE job_id=?", (jid,))
        assert not identity_refs.availability(t.project+1, t.aid)['adapters']
        assert not identity_refs.availability(t.project, t.aid+1)['adapters']
        assert identity_refs.availability(t.project, t.aid)['adapters'][0]['id'] == jid
        assert submit(c, t, dict(spec, base='sdxl')).status_code == 409
        samples = t.plan['samples']
        held = dict(spec, dataset=dict(samples=[samples[0], dict(samples[1], holdout=True)]))
        rejected = submit(c, t, held)
        assert rejected.status_code == 409 and '留出' in rejected.text
        result = submit(c, t, spec)
        assert result.status_code == 202, result.text
        frozen = repo.rows(t.project)[0]['spec']['identity']['lora']
        assert frozen['digest'] == digest and len(frozen['parents']) == 2
        with (t.folder / name).open('ab') as fh:
            fh.write(b'changed')
        monkeypatch.setattr(local_render, 'render', lambda *a, **kw: pytest.fail('unexpected render'))
        assert worker.run_once() == result.json()['jobs'][0]
        assert jobs.get(result.json()['jobs'][0])['status'] == 'failed'


@pytest.mark.parametrize('roles,init', [(['portrait'], False), (['detail', 'depth'], False),
                                       (['portrait', 'depth'], True), (['portrait', 'openpose'], False)])
def test_upload_rejects_missing_roles_or_unsafe_path(tmp_path, monkeypatch, roles, init):
    monkeypatch.setattr(http, '_comfyui_upload_image', lambda *args: pytest.fail('unexpected upload'))
    graph = {}
    paths = {}
    for key in roles:
        graph[key] = dict(class_type='LoadImage', inputs=dict(image='__CONTROL_'+key+'__'))
        path = tmp_path / f'control-{key}.png'
        path.write_bytes(b'fixture')
        paths[key] = str(path)
    if 'openpose' in paths:
        paths['portrait'] = paths['openpose']
    with pytest.raises(ValueError):
        http._upload_controls(dict(control_images=paths, init_image=init), graph,
                              'http://127.0.0.1:1', tmp_path / 'receipt.json', {}, 5)
