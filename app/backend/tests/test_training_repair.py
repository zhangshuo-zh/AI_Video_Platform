"""Repair proposals must preserve the rest of the frame and never skip training review."""
import io
import json

import pytest
from PIL import Image

import config
import worker
from repositories import training_supplements as repo
from repositories.jobs import jobs
from services.training_pkg import local_render, repair_core as core, sample_repair, sample_review, training_images
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch, decide, upload


def current(c, t):
    return c.get(t.api).json()['supplements'][0]


def candidate(c, t):
    assert upload(c, t, batch(t)).status_code == 201
    item = current(c, t)
    api = f"{t.api}/supplements/{item['id']}/repair"
    return item, api, dict(proof=item['proof'], target='pendant', points=[[12, 50], [43, 114]])


def submit(c, api, edit, result, fmt='PNG'):
    buffer = io.BytesIO()
    result.save(buffer, fmt)
    return c.post(api+'/import', data={'spec': json.dumps(edit)}, files={'file': ('unsafe.png', buffer.getvalue())})


def choice(item, action='adopt'):
    return dict(action=action, checked=['outside', 'detail'], ticket=item['repair']['ticket'],
                proof=item['proof'], after=item['repair']['proof'])


def test_polygon_protection_and_rotated_reference():
    original = Image.new('RGB', (320, 256), 'black')
    ref = Image.new('RGB', original.size, 'blue')
    ref.paste('red', (0, 0, 22, 44))
    data = dict(proof=training_images.image_digest(original), target='sword',
                points=[[20, 40], [52, 40], [52, 116], [10, 116]],
                guide=dict(ref='a/b', points=[[0, 0], [43, 43]], angle=90, lock=True))
    edit = core.Edit(**data)
    crop, mask = core.prepare(original, edit, ref)
    assert crop.size == mask.size == (640, 640) and mask.getextrema()[0] == (0, 255)
    result = core.merge(original, edit, Image.new('RGB', crop.size, 'yellow'), ref)
    stats = core.compare(original, result, edit, ref)
    assert 0 < stats['locked'] < stats['changed'] <= stats['selected']
    assert result.getpixel((31, 50)) == (255, 0, 0) and result.getpixel((31, 95)) == (0, 0, 255)
    result.putpixel((11, 41), (1, 0, 0))
    with pytest.raises(ValueError, match='选区外'):
        core.compare(original, result, edit, ref)
    result.putpixel((11, 41), (0, 0, 0))
    result.putpixel((31, 50), (254, 0, 0))
    with pytest.raises(ValueError, match='锁定'):
        core.compare(original, result, edit, ref)
    with pytest.raises(ValueError, match='画布'):
        core.merge(original, edit, ref, ref)


@pytest.mark.parametrize('points', [[[1, 1], [320, 55]], [[0, 0], [299, 199]], [[0, 0], [4, 8]],
                                   [[10, 10], [50, 50], [100, 100]]])
def test_bad_regions(points):
    with pytest.raises(ValueError):
        core.selection((320, 256), points)


def test_review_evidence_and_lineage(training, as_role, monkeypatch):
    t = training
    with as_role('admin') as c:
        item, api, edit = candidate(c, t)
        monkeypatch.setattr(training_images, 'resolve', lambda k: ('loopback', 'mock'))
        monkeypatch.setattr(training_images, 'recognize', lambda *a: dict.fromkeys(sample_review.DIMENSIONS, 'uncertain'))
        inspect = api.removesuffix('/repair')+'/inspect'
        payload = dict(model='a'*64, proof=item['proof'])
        assert c.post(inspect, json=payload).status_code == 200
        original = Image.new('RGB', (320, 256), 'red')
        assert submit(c, api, edit, original).status_code == 409
        result = original.copy()
        result.putpixel((30, 60), (255, 0, 1))
        assert submit(c, api, edit, result, 'JPEG').status_code == 409
        result.putpixel((30, 115), (255, 0, 1))
        assert submit(c, api, edit, result).status_code == 409
        result.putpixel((30, 115), (255, 0, 0))
        assert submit(c, api, edit, result).status_code == 201
        assert submit(c, api, edit, result).status_code == 409
        draft = current(c, t)
        assert draft['repair']['stats']['changed'] == 1
        assert c.post(inspect, json=payload).status_code == 409
        assert decide(c, t, item, action='reject', note='旧页').status_code == 409
        assert decide(c, t, item, note='旧页').status_code == 409
        action = choice(draft)
        for patch in (dict(ticket='f'*32), dict(checked=['detail']), dict(after='a'*64)):
            assert c.post(api+'/review', json=dict(action, **patch)).status_code == 409
        assert c.post(api+'/review', json=action).status_code == 200
        assert c.post(api+'/review', json=action).status_code == 409
        updated = current(c, t)
        assert updated['proof'] == action['after'] and updated['repair_count'] == 1
        assert updated['status'] == 'pending' and not updated['inspection']
        assert decide(c, t, item).status_code == 409
        assert decide(c, t, item, action='reject', note='旧版').status_code == 409
        assert submit(c, api, dict(edit, proof=updated['proof']), original).status_code == 409
        assert decide(c, t, updated).status_code == 200
        assert {item['ref'], updated['ref']} <= set(repo.files(project=t.project))
        assert item['proof'] in repo.rows(t.project, approved=True)[0]['spec']['parents']


def test_repair_scope_discard_and_drift(training, as_role, fresh_project):
    t = training
    other = fresh_project()
    with as_role('admin') as c:
        item, api, edit = candidate(c, t)
        a, b = item['repair_refs']
        preview = api+'/preview'
        assert c.post(preview.replace(t.api, f'/api/workbench/{other}/training'), json=edit).status_code == 409
        assert c.post(preview, json=dict(edit, proof='f'*64)).status_code == 409
        guide = dict(ref='../no', points=edit['points'], lock=True)
        assert c.post(preview, json=dict(edit, guide=guide)).status_code == 409
        assert c.post(preview, json=dict(edit, guide=dict(guide, ref=a))).json()['mask']
        edit['guide'] = dict(guide, ref=b, lock=False)
        result = Image.new('RGB', (320, 256), 'red')
        result.paste('green', (15, 50, 25, 55))
        assert submit(c, api, edit, result).status_code == 201
        proposal = choice(current(c, t))
        Image.new('RGB', (256, 256), 'orange').save(config.FILES_DIR/b)
        assert c.post(api+'/review', json=proposal).status_code == 409
        assert c.post(api+'/review', json=dict(proposal, action='discard')).status_code == 200
        assert current(c, t)['proof'] == item['proof']
        assert c.post(preview, json=edit).status_code == 409
        assert decide(c, t, item).status_code == 200


def test_repair_worker_and_cancel(training, as_role, monkeypatch):
    t = training
    monkeypatch.setattr(local_render, 'endpoint', lambda: 'http://127.0.0.1:1')
    generate = sample_repair.generate

    def simulated(job, folder, run):
        def render(argv):
            req = json.loads((folder/argv[-1]).read_text())
            graph = req['workflow']
            assert req['init_image'] == str(folder/'repair-source.png')
            assert req['control_images'] == {'repair': str(folder/'control-repair.png')}
            assert graph[graph['6']['inputs']['latent_image'][0]]['class_type'] == 'SetLatentNoiseMask'
            Image.new('RGB', (640, 640), 'blue').save(req['output'])
        return generate(job, folder, render)

    monkeypatch.setattr(sample_repair, 'generate', simulated)
    with as_role('admin') as c:
        item, api, edit = candidate(c, t)
        r = c.post(api, json=edit)
        assert r.status_code == 202, r.text
        jid = r.json()['job']
        assert c.post(api, json=edit).status_code == 409
        assert c.post(api+'/review', json=choice(current(c, t), 'discard')).status_code == 409
        assert worker.run_once() == jid
        assert jobs.get(jid)['status'] == 'succeeded', dict(jobs.get(jid))
        updated = current(c, t)
        assert updated['repair']['stats']['outside'] == 0
        assert c.post(api+'/review', json=choice(updated)).status_code == 200
        after = current(c, t)
        assert after['proof'] == updated['repair']['proof']
        jid = c.post(api, json=dict(edit, proof=after['proof'])).json()['job']
        (t.folder/'noobaiXLNAIXL_epsilonPred11Version.safetensors').write_bytes(b'changed')
        assert worker.run_once() == jid and jobs.get(jid)['status'] == 'failed'
        assert c.post(api+'/review', json=choice(current(c, t), 'discard')).status_code == 200
        assert decide(c, t, after).status_code == 200


def test_engine_binds_both_files_before_upload(tmp_path, monkeypatch):
    import engine_http_run as runner

    uploads = []
    monkeypatch.setattr(runner, '_comfyui_upload_image', lambda ep, path, *a: uploads.append(path) or path.name)
    edit = core.Edit(proof='a'*64, target='other', points=[[20, 20], [50, 50]])
    graph = core.graph(edit, 'noobai-xl')
    mask = tmp_path/'control-repair.png'
    init = tmp_path/'repair-source.png'
    mask.write_bytes(b'map')
    init.write_bytes(b'patch')
    req = dict(init_image=str(init), control_images={'repair': str(mask)})

    def check(body, endpoint='http://127.0.0.1:8188'):
        runner._upload_controls(body, graph, endpoint, tmp_path/'patch.receipt.json', {}, 1)

    with pytest.raises(ValueError):
        check(req, 'http://other:8188')
    for bad in (dict(init_image=str(mask)), dict(control_images={'repair': str(init)}),
                dict(control_images={'repair': str(mask), 'depth': str(init)})):
        with pytest.raises(ValueError):
            check(dict(req, **bad))
    assert not uploads
    check(req)
    assert uploads == [mask] and any(n['inputs'].get('image') == mask.name for n in graph.values())


def test_holdout_cannot_be_used_for_repair(training, as_role):
    t = training
    with as_role('admin') as c:
        spec = batch(t)
        holdout = spec['dataset']['samples'][1]
        holdout['holdout'] = True
        assert upload(c, t, spec).status_code == 201
        item = current(c, t)
        assert holdout['ref'] not in item['repair_refs']
        points = [[10, 10], [30, 30]]
        edit = dict(proof=item['proof'], target='crown', points=points, guide=dict(ref=holdout['ref'], points=points))
        assert c.post(t.api+f"/supplements/{item['id']}/repair/preview", json=edit).status_code == 409


def test_second_repair_can_sample_its_own_verified_pixels(training, as_role):
    t = training
    with as_role('admin') as c:
        item, api, edit = candidate(c, t)
        result = Image.new('RGB', (320, 256), 'red')
        result.paste('green', (12, 50, 44, 115))
        assert submit(c, api, edit, result).status_code == 201
        assert c.post(api+'/review', json=choice(current(c, t))).status_code == 200
        latest = current(c, t)
        guide = dict(ref=core.CURRENT, points=edit['points'], lock=True)
        second = dict(edit, proof=latest['proof'], points=[[60, 50], [91, 114]], guide=guide)
        assert c.post(api+'/preview', json=second).status_code == 200
        result.putpixel((63, 53), (0, 0, 0))
        assert submit(c, api, second, result).status_code == 409
        result.paste('green', (60, 50, 92, 115))
        assert submit(c, api, second, result).status_code == 201
        assert c.post(api+'/review', json=choice(current(c, t))).status_code == 200
        final = current(c, t)
        assert final['repair_count'] == 2 and final['ref'] != latest['ref']
        assert decide(c, t, final).status_code == 200
        spec = repo.rows(t.project, approved=True)[0]['spec']
        assert {item['proof'], latest['proof']} <= set(spec['parents']) and core.CURRENT not in spec['sources']
