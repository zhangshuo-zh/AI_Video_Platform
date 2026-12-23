"""Training checks must bind project, step and evidence independently."""
import json

import pytest
from PIL import Image

import config
from repositories import training_storage as repo
from repositories.jobs import jobs
from services.errors import JobInvalid
from services.training_pkg import lora_compare, lora_training, lora_use, local_render, studio
from test_training_storage import training as training
import worker


def test_personal_recipe(training, as_role, fresh_project):
    t = training
    other = fresh_project()
    url = t.api + '/datasets'
    with as_role('admin') as c:
        key = c.post(url, json=dict(plan=t.plan)).json()['id']
        assert c.post(url, json=dict(plan=t.plan)).json()['id'] == key
        assert c.post(url, json=dict(plan=t.plan, holdouts=[dict(t.plan['samples'][0], view='正面')])).status_code == 409
        assert c.post(url, json=dict(plan=dict(t.plan, save_every=2))).status_code == 422
        assert not repo.datasets(t.project, -1)
        assert c.delete(f'/api/workbench/{other}/training/datasets/{key}').status_code == 409
        data = c.get(t.api).json()
        assert data['datasets'][0]['plan']['samples'][0]['caption'] == 'portrait'
        assert c.delete(url+f'/{key}').status_code == 200
        assert not c.get(t.api).json()['datasets']
        assert (config.FILES_DIR / t.plan['samples'][0]['ref']).exists()


def test_same_digest_different_steps(training, as_role, monkeypatch):
    t = training
    script = t.folder / 'sdxl_train_network.py'
    script.write_text(script.read_text()+"""
assert sys.argv[sys.argv.index('--save_every_n_steps')+1]=='1'
for step in [1,2]:
 (out/f'adapter-step{step:08d}.safetensors').write_bytes((out/'adapter.safetensors').read_bytes())
""")
    original = lora_compare.run_comparison

    def fake(job, folder, run):
        def render(argv):
            request = json.loads((folder / argv[-1]).read_text())
            Image.new('RGB', (16, 16)).save(request['output'])
        return original(job, folder, render)
    monkeypatch.setattr(lora_compare, 'run_comparison', fake)
    with as_role('admin') as c:
        jid = c.post(t.api, json=dict(t.plan, steps=3, save_every=1)).json()['id']
        assert worker.run_once() == jid
        assert jobs.get(jid)['status'] == 'succeeded'
        base = t.api + f'/{jid}'
        assert c.post(base+'/compare?step=3').status_code == 409
        cid = c.post(base+'/compare?step=1').json()['id']
        cid2 = c.post(base+'/compare?step=2').json()['id']
        assert cid != cid2
        assert worker.run_once() == cid
        assert worker.run_once() == cid2
        url = base + f'/approve/{cid}'
        assert c.post(url).status_code == 409
        assert c.post(url+'?step=2').status_code == 409
        name = c.post(url+'?step=1').json()['name']
        assert c.post(url+'?tier=release&step=1').status_code == 409
        assert '-s1-' in name
        assert c.post(base + f'/approve/{cid2}?step=2').json()['name'] != name
        cards = c.get(t.api).json()['tasks'][0]['points']
        assert [p['steps'] for p in cards] == [1, 2, 3]
        assert [p['tier'] for p in cards] == ['trial', 'trial', None]
        assert cards[0]['comparison']['id'] == cid
        assert len(c.get(t.api+'?library=true').json()['items']) == 2
        with pytest.raises(JobInvalid, match='其他项目'):
            lora_use.check_release(dict(lora=name), t.project+1)
        _, path, _ = lora_training.candidate(t.project, jid, 1)
        path.write_bytes(b'changed')
        assert c.post(base+'/compare?step=1').status_code == 409
        assert lora_training.candidate(t.project, jid, 2)[2]


def test_incomplete_checkpoints(training, as_role):
    with as_role('admin') as c:
        assert c.post(training.api, json=dict(training.plan, steps=7, save_every=1)).status_code == 422
        jid = c.post(training.api, json=dict(training.plan, save_every=1)).json()['id']
        assert worker.run_once() == jid
        assert jobs.get(jid)['status'] == 'failed'
        assert not c.get(training.api).json()['tasks'][0]['points']


def test_local_not_cloud_tunnel(monkeypatch):
    cloud = dict(engine_code='comfyui', enabled=True, cloud_provider='autodl', endpoint='http://127.0.0.1:9999')
    nodes = [cloud]
    monkeypatch.setattr(local_render.engine_instances, 'instances', lambda: nodes)
    with pytest.raises(ValueError, match='本机'):
        local_render.endpoint()
    nodes.append(dict(cloud, cloud_provider='local', endpoint='http://localhost:8123'))
    assert local_render.endpoint() == 'http://localhost:8123'


def test_memory_log_completion(tmp_path):
    f = tmp_path / 'test.jsonl'
    f.write_text('{"mps_driver":600,"rss":900}\n')
    assert studio._peak(f, f.stat().st_size, 1) is None
    with f.open('a') as out:
        out.write('{"mps_driver":300,"exit":"done"}\n')
    assert studio._peak(f, f.stat().st_size, 2) == 600
