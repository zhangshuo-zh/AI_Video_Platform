"""Offline contract tests for the remote boundary and the actual Worker → review chain."""
import hashlib
import io
import json
import zipfile
from pathlib import Path

from PIL import Image
import pytest

import config
from db import get_conn
import jobfiles
from repositories.jobs import jobs
from services.training_pkg import cloud_bundle, cloud_ssh, lora_audit, lora_training
import worker
from test_training_storage import training as training


def weight(step):
    header = json.dumps({'lora_unet_x.lora_'+side+'.weight': dict(shape=[2, 2], dtype='F16',
                           data_offsets=[i*8, i*8+8]) for i, side in enumerate(['up', 'down'])}).encode()
    return len(header).to_bytes(8, 'little') + header + bytes([step]) * 16


def image(index):
    data = io.BytesIO()
    Image.new('RGB', (512, 512), (15*index, 140, 120)).save(data, 'PNG')
    return data.getvalue()


def response(node, signature, dest, broken='', *, adaptive=False):
    from services.training_pkg import strength_grid
    manifest = strength_grid.manifest(42, adaptive)
    contents = {name: image(i % 17) for i, (name, _) in enumerate(manifest)}
    marks = []
    for i, step in enumerate(strength_grid.steps(adaptive)):
        key = f'adapter-step{step:08d}.safetensors' if step != 300 else 'adapter.safetensors'
        contents[key] = weight(i)
        marks.append(dict(step=step, sha256=hashlib.sha256(contents[key]).hexdigest(), peak_mib=6144,
                          seconds=30*(i+1)))
    device = dict(name='Offline GPU', total=30000, base=node.base_sha)
    train = dict(signature=signature, device=device, rows=marks, started=5, ended=96, seconds=91, peak_mib=6200)
    render = dict(started=100, ended=125, seconds=25, reserved_mib=8200, allocated_mib=7500,
                  rows=[dict(name=name, seed=seed) for name, seed in manifest])
    hashes = {key: hashlib.sha256(value).hexdigest() for key, value in contents.items()}
    receipt = dict(signature=signature, train=train, render=render, hashes=hashes)
    if broken == 'seed':
        render['rows'][4]['seed'] += 1
    if broken == 'step':
        marks[0]['step'] = 300
    if broken == 'signature':
        receipt['signature'] = 'a'
    if broken == 'tamper':
        contents['300-w50-4.png' if adaptive else '100-1.png'] = contents['200-1.png']
    if broken == 'extra':
        contents['../bad'] = b'!'
    if broken == 'timing':
        train['seconds'] = 10
    with zipfile.ZipFile(dest, 'x') as archive:
        archive.writestr('receipt.json', json.dumps(receipt))
        for name, data in contents.items():
            archive.writestr(name, data)
    return cloud_bundle.sha(dest)


@pytest.fixture
def node():
    return cloud_ssh.Node(profile='test', user='remote', host='test.invalid', port=4333, root='/srv/test',
                          python='/bin/python3', base_sha=hashlib.sha256(b'base').hexdigest(), hourly_micros=1580000)


@pytest.fixture
def sweep(training, node, monkeypatch):
    t = training
    aid = t.plan['samples'][0]['asset']
    refs = [dict(asset=aid, ref=f'{aid}/hold{i}.png', caption=label)
            for i, label in enumerate(['front', 'side', 'smile'])]
    for i, spec in enumerate(refs):
        Image.new('RGB', (256, 256), (210, 40*i, 30)).save(config.FILES_DIR / spec['ref'])
    with get_conn() as conn:
        conn.execute('UPDATE asset SET ref_images=? WHERE id=?',
                     (json.dumps([v['ref'] for v in t.plan['samples'] + refs]), aid))
    monkeypatch.setattr(lora_training, 'environment', lambda **kw: dict(issues=[], bases={'noobai-xl': True}))
    monkeypatch.setattr(lora_audit, 'resolve', lambda key: ('http://127.0.0.1:1', 'mock'))
    monkeypatch.setattr(lora_audit, 'inspect_pair', lambda *args: dict.fromkeys(lora_audit.FIELDS, 'uncertain'))
    monkeypatch.setattr(cloud_ssh, 'node', lambda: node)
    monkeypatch.setattr(cloud_ssh, 'call', lambda target, action: dict(base=node.base_sha, name='GPU', ready=True, free=18000))
    t.request = dict(plan=dict(t.plan, steps=300, save_every=100, resolution=512, rank=8), cloud=True,
                     profile='test', review=dict(model='a'*64, samples=refs))
    return t


def test_cloud_worker_receipts_and_trials(sweep, monkeypatch, as_role):
    t = sweep
    calls = []

    def fake(node, token, signature, bundle, dest, *args):
        with zipfile.ZipFile(bundle) as archive:
            assert len(archive.namelist()) == 5
            request = archive.read('request.json')
            assert b'hold' not in request and b'"asset"' not in request
            assert 'side' == json.loads(request)['probes'][1]['3']['inputs']['text']
            assert hashlib.sha256(request).hexdigest() == signature
        calls.append(token)
        return response(node, signature, dest)

    monkeypatch.setattr(cloud_ssh, 'retrieve', fake)
    with as_role('admin') as c:
        assert c.post(t.api, json=t.request).status_code == 409
        proof = c.post(t.api+'/check', json=t.request).json()
        assert 'host' not in proof and proof['free_mib'] == 18000
        t.request['confirm'] = proof['confirm']
        assert c.post(t.api, json=dict(t.request, plan=dict(t.request['plan'], seed=81))).status_code == 409
        job = c.post(t.api, json=t.request).json()['id']
        assert c.post(t.api, json=t.request).json()['id'] == job
        assert worker.run_once() == job
        parent = jobs.get(job)
        assert parent['status'] == 'succeeded', parent['error_message']
        assert parent['execution_mode'] == 'cloud' and parent['cost_micros'] == 52667
        assert parent['billable_status'] == 'pending_reconciliation'
        assert len(json.loads(parent['result_paths_json'])) == 15
        comparisons = [worker.run_once() for _ in range(3)]
        assert all(jobs.get(k)['status'] == 'succeeded' for k in comparisons)
        task = c.get(t.api).json()['tasks'][0]
        assert task['cloud_run']['gap_seconds'] == 4
        assert [pt['timing']['seconds'] for pt in task['points']] == [30, 60, 90]
        for pt, cid in zip(task['points'], comparisons, strict=True):
            assert pt['comparison']['id'] == cid
            assert pt['comparison']['scores']['identity']['uncertain'] == 12
            assert not pt['comparison']['eligible']
            left = jobfiles.job_dir(job) / 'outputs' / f"{pt['steps']}-1.png"
            right = jobfiles.job_dir(cid) / 'outputs' / 'after-2.png'
            assert left.read_bytes() == right.read_bytes()
        assert len(calls) == 1
        url = f'{t.api}/{job}/approve/{comparisons[1]}?step=200'
        assert c.post(url).status_code == 200
        assert c.post(url+'&tier=release').status_code == 409
        assert c.post(f'{t.api}/{job}/approve/{comparisons[1]}?step=100').status_code == 409


@pytest.mark.parametrize('defect', ['seed', 'step', 'tamper', 'signature', 'extra', 'timing'])
@pytest.mark.parametrize('adaptive', [False, True])
def test_no_mixed_receipts(node, tmp_path, defect, adaptive):
    target = tmp_path / 'result.zip'
    digest = response(node, 'x', target, defect, adaptive=adaptive)
    frozen = dict(plan=dict(seed=42), cloud=dict(node.model_dump(), adaptive=adaptive))
    with pytest.raises(ValueError):
        cloud_bundle.unpack(target, digest, 'x', frozen, tmp_path)


def test_node_selection_and_privacy(node, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DB_PATH', tmp_path / 'db')
    path = tmp_path / 'training-cloud.json'
    path.write_text(node.model_dump_json())
    path.chmod(0o644)
    assert cloud_ssh.node() is None
    path.chmod(0o600)
    assert cloud_ssh.node() == node
    for k, v in [('host', '-F'), ('root', '/tmp/../bin'), ('python', '/tmp/test;run')]:
        path.write_text(json.dumps(dict(node.model_dump(), **{k: v})))
        assert cloud_ssh.node() is None


def test_preflight_refuses_unsafe_requests(sweep, monkeypatch, as_role):
    t = sweep
    url = t.api+'/check'
    with as_role('admin') as c:
        assert c.post(url, json=dict(t.request, host='test.local')).status_code == 422
        assert c.post(url, json=dict(t.request, profile='elsewhere')).status_code == 409
        assert c.post(url, json=dict(t.request, plan=dict(t.request['plan'], rank=16))).status_code == 409
        monkeypatch.setattr(cloud_ssh, 'call', lambda target, action: dict(base=target.base_sha, ready=False))
        assert c.post(url, json=t.request).status_code == 409


def test_reconnect_only_fetches_original(node, monkeypatch, tmp_path):
    calls = []
    def remote(target, action, *args, **kwargs):
        calls.append(action)
        if action == 'fetch':
            return
        return dict(state='done', sha256='x')
    monkeypatch.setattr(cloud_ssh, 'call', remote)
    assert cloud_ssh.retrieve(node, 'a'*32, 'b'*64, None, tmp_path/'out', lambda: None, None, None) == 'x'
    assert calls == ['status', 'fetch']


def test_guard_before_upload_or_cancel(node, tmp_path, monkeypatch):
    from worker_pkg.helpers import Cancelled

    calls = []

    def request(target, action, *args, **kw):
        calls.append(action)
        return {'state': 'absent', 'ready': False}

    def cancel():
        raise Cancelled('user')

    monkeypatch.setattr(cloud_ssh, 'call', request)
    args = node, 'a'*32, 'b'*64, None, tmp_path/'out'
    with pytest.raises(ValueError, match='未传输'):
        cloud_ssh.retrieve(*args, lambda: None, None, None)
    assert calls == ['status', 'probe']
    with pytest.raises(Cancelled):
        cloud_ssh.retrieve(*args, cancel, None, None)
    assert calls[-1] == 'cancel'


def test_remote_recipe_rejects_unsafe_arguments(sweep, tmp_path):
    import runpy

    script = Path(__file__).resolve().parents[3] / 'tools/training_cloud_agent.py'
    agent = runpy.run_path(str(script))
    plan = lora_training.Plan.model_validate(sweep.request['plan'])
    frozen, _ = lora_training.prepare(sweep.project, plan)
    frozen['cloud'] = dict(base_sha='f'*64, audit=lora_audit.freeze(
        sweep.project, frozen, lora_audit.Review.model_validate(sweep.request['review'])))
    folder = tmp_path/'request'
    folder.mkdir()
    bundle, signature = cloud_bundle.pack(sweep.project, frozen, folder)
    remote = tmp_path/'remote'
    remote.mkdir()
    dest = remote/'input.zip'
    dest.write_bytes(bundle.read_bytes())
    data = agent['unpack'](remote, signature)
    assert data['marks'] == [100, 200, 300]
    data['options'][5] = '../../outside'
    raw = json.dumps(data).encode()
    with zipfile.ZipFile(dest, 'w') as archive:
        archive.writestr('request.json', raw)
        for name in data['hashes']:
            archive.write(folder/name, name)
    with pytest.raises(ValueError):
        agent['unpack'](remote, hashlib.sha256(raw).hexdigest())
