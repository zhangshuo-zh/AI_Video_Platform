import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import config
import jobfiles
import managed_storage as fs
import model_parts
import worker
from db import get_conn
from repositories.content import assets
from repositories.jobs import jobs
from services.training_pkg import lora_compare as compare, lora_training as train, training_images


def test_temporary_ownership(tmp_path, monkeypatch):
    monkeypatch.delenv("FASTVIDEO_KEEP_TMP", raising=False)
    # Deliberate stale records belong to this fixture, not to the outer test run.
    with tempfile.TemporaryDirectory(dir=tmp_path) as base:
        _check_ownership(Path(base), monkeypatch)


def _check_ownership(tmp_path, monkeypatch):
    foreign = tmp_path / 'fv-unknown'
    foreign.mkdir()
    sentinel = foreign / 'data'
    sentinel.write_bytes(b'keep')
    live = fs.TestRun(base=tmp_path)
    monkeypatch.setenv('FASTVIDEO_TEST_KEEP_HOURS', '0')
    failed = fs.TestRun(base=tmp_path)
    assert fs.reap(tmp_path)[0] == 0
    failed.finish(True)
    assert failed.path.exists() and fs.reap(tmp_path, dry_run=True)[0] == 1
    assert fs.reap(tmp_path)[0] == 1 and not failed.path.exists()
    live.finish()
    assert not live.path.exists() and sentinel.exists()
    stale = fs.TestRun(base=tmp_path)
    stale.finish(True)
    stale.path.rename(tmp_path / 'detached')
    stale.path.symlink_to(foreign)
    assert fs.reap(tmp_path)[0] == 0 and sentinel.exists()


def test_parts(tmp_path, monkeypatch):
    monkeypatch.setenv('FASTVIDEO_DOWNLOAD_DIR', str(tmp_path))
    digest = hashlib.sha256(b'abcd').hexdigest()
    r = model_parts.receive('complete.bin', digest, [b'ab', b'cd'])
    assert r['removed'] == 4 and (tmp_path / 'complete.bin').read_bytes() == b'abcd', r
    assert model_parts.inspect(r['id'], execute=True)['removed'] == 0
    with pytest.raises(ValueError):
        model_parts.receive('failed.bin', digest, [b'bad'])
    (tmp_path / 'unknown.part').write_bytes(b'mine')
    assert model_parts.preview()['eligible'] == 0
    assert (tmp_path / 'unknown.part').exists()
    with monkeypatch.context() as patch:
        patch.setattr(fs, 'occupied', lambda _: True)
        blocked = model_parts.receive('later.bin', digest, [b'abcd'])
    row = model_parts.inspect(blocked['id'])
    assert row['bytes'] == 4
    part = tmp_path / row['id'] / '0.chunk'
    part.write_bytes(b'fake')
    assert model_parts.inspect(row['id'], execute=True, expected=row['proof'])['removed'] == 0
    assert part.exists()


def test_archive(fresh_project, as_role):
    project = fresh_project()
    api = f'/api/workbench/{project}/storage'
    job = jobs.create(dict(project_id=project, execution_mode='local', capability='image', kind='image',
                           provider_code='mock', model_code='sample'))
    jid = job['id']
    folder = jobfiles.ensure_dirs(jid)[1]
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed' WHERE id=?", (jid,))
    path = folder / 'preview-a.png'
    path.write_bytes(b'original')
    (folder / 'final.png').write_bytes(b'final')
    (folder / 'tmp-link').symlink_to(path)
    with as_role('viewer') as c:
        assert c.get(api).status_code == 403
    with as_role('admin') as c:
        assert c.get(api).json()['eligible'] == 0
        os.utime(path, (1, 1))
        rows = c.get(api).json()
        assert rows['eligible'] == 1, rows
        data = dict(job=jid, name=path.name, proof=next(i['proof'] for i in rows['items'] if not i['reason']))
        assert c.post(api, json=dict(data, action='pin')).status_code == 200
        assert c.get(api).json()['eligible'] == 0
        assert c.post(api, json=dict(data, action='unpin')).status_code == 200
        assert c.post(api, json=dict(data, action='isolate')).status_code == 200
        assert not path.exists()
        path.write_bytes(b'new')
        assert c.post(api, json=dict(data, action='restore')).status_code == 409
        path.unlink()
        assert c.post(api, json=dict(data, action='restore')).status_code == 200
        assert path.read_bytes() == b'original'
        assert c.post(api, json=dict(data, action='isolate')).status_code == 409
        assert (folder / 'final.png').exists()


@pytest.fixture
def training(fresh_project, monkeypatch, tmp_path, clean_queue):
    project = fresh_project()
    asset = assets.create(project, 'character', '岑听澜', '', '', [])['id']
    folder = config.FILES_DIR / str(asset)
    folder.mkdir(parents=True, exist_ok=True)
    refs = [f'{asset}/sample{i}.png' for i in range(2)]
    for i, ref in enumerate(refs):
        Image.new('RGB', (256, 256), (40, 50, 100+i)).save(config.FILES_DIR / ref)
    with get_conn() as c:
        c.execute('UPDATE asset SET ref_images=? WHERE id=?', (json.dumps(refs), asset))
    monkeypatch.setenv('FASTVIDEO_TRAIN_PYTHON', sys.executable)
    for key in ('SD_SCRIPTS', 'CHECKPOINTS', 'LORA_DIR'):
        monkeypatch.setenv('FASTVIDEO_' + key, str(tmp_path))
    script = tmp_path / 'sdxl_train_network.py'
    script.write_text("""import sys,json,pathlib
assert len(list(pathlib.Path(sys.argv[sys.argv.index('--train_data_dir')+1]).rglob('*.txt'))) == 2
out=pathlib.Path(sys.argv[sys.argv.index('--output_dir')+1])
h=json.dumps({'lora_unet_x.lora_'+side+'.weight':dict(shape=[2,2],dtype='F16',data_offsets=[i*8,i*8+8])
              for i,side in enumerate(['up','down'])}).encode()
print('50%')
(out/'adapter.safetensors').write_bytes(len(h).to_bytes(8,'little')+h+bytes(16))
""")
    (tmp_path / train.BASES['noobai-xl']).write_bytes(b'base')
    monkeypatch.setattr(train, 'environment', lambda: dict(issues=[], bases={'noobai-xl': True}))
    monkeypatch.setattr(compare, 'endpoint', lambda: 'http://127.0.0.1:1')
    return SimpleNamespace(project=project, api=f'/api/workbench/{project}/training', folder=tmp_path,
        plan=dict(name='rain', steps=2, samples=[dict(asset=asset, ref=ref, caption='portrait') for ref in refs]))


def test_training_roundtrip(training, as_role, monkeypatch):
    from worker_pkg.rss import _RssWatch

    t = training
    stop = _RssWatch.stop

    def sample(watch):
        stop(watch)
        return 43210

    monkeypatch.setattr(_RssWatch, 'stop', sample)
    with as_role('editor') as c:
        assert c.post(t.api, json=t.plan).status_code == 403
    with as_role('admin') as c:
        assert len(c.get(t.api).json()['assets']) == 2
        assert c.post(t.api + '/check', json=dict(t.plan, samples=[t.plan['samples'][0]]*2)).status_code == 409
        assert c.post(t.api, json=dict(t.plan, rank=999)).status_code == 422
        r = c.post(t.api, json=t.plan)
        assert r.status_code == 202, r.text
        jid = r.json()['id']
        assert c.post(t.api, json=t.plan).json()['id'] == jid
        assert worker.run_once() == jid
        job = jobs.get(jid)
        assert job['status'] == 'succeeded', dict(job)
        assert json.loads(job['resources_json'])['child_peak_rss_sampled_kb'] == 43210
        base = t.api + f'/{jid}'
        assert c.post(base + '/approve/1').status_code == 409
        cid = c.post(base + '/compare').json()['id']
        real_execute = compare.run_comparison

        def mock_comfy(job, folder, run):
            def render(argv):
                request = json.loads((folder / argv[-1]).read_text())
                graph = request['workflow']
                assert graph['6']['inputs']['seed'] == 42
                assert ('2' in graph) == request['output'].endswith('after.png')
                Image.new('RGB', (16, 16)).save(request['output'])
            return real_execute(job, folder, render)
        monkeypatch.setattr(compare, 'run_comparison', mock_comfy)
        assert worker.run_once() == cid
        assert 'child_peak_rss_sampled_kb' not in json.loads(jobs.get(cid)['resources_json'])
        assert jobs.get(cid)['status'] == 'succeeded', dict(jobs.get(cid))
        assert not list(t.folder.glob('fv-preview-*'))
        approved = c.post(base + f'/approve/{cid}')
        assert approved.status_code == 200, approved.text
        assert (t.folder / approved.json()['name']).exists()
        assert c.post(base + f'/approve/{cid}').json() == approved.json()
        assert c.get(t.api).json()['tasks'][0]['approved'] == approved.json()['name']


def test_training_cancel_and_drift(training, as_role):
    with as_role('admin') as c:
        jid = c.post(training.api, json=training.plan).json()['id']
        jobs.request_cancel(jid)
        assert jobs.get(jid)['status'] == 'cancelled'
        jid = c.post(training.api, json=training.plan).json()['id']
        Image.new('RGB', (256, 256)).save(config.FILES_DIR / training.plan['samples'][0]['ref'])
        assert worker.run_once() == jid
        assert jobs.get(jid)['status'] == 'failed'
        assert not list(jobfiles.job_dir(jid).rglob('*.safetensors'))


def test_running_cancel_retry(training, as_role):
    import threading
    import time

    script = training.folder / 'sdxl_train_network.py'
    good = script.read_text()
    script.write_text("import time\nprint('20%',flush=True)\ntime.sleep(60)\n")
    with as_role('admin') as c:
        jid = c.post(training.api, json=training.plan).json()['id']
        thread = threading.Thread(target=worker.run_once)
        thread.start()
        try:
            for _ in range(80):
                if (jobs.get(jid)['progress'] or 0) >= .2:
                    break
                time.sleep(.05)
            assert (jobs.get(jid)['progress'] or 0) >= .2
        finally:
            jobs.request_cancel(jid)
            thread.join(10)
        assert not thread.is_alive()
        assert jobs.get(jid)['status'] == 'cancelled'
        script.write_text(good)
        response = c.post(f'/api/jobs/{jid}/retry')
        assert response.status_code == 202, response.text
        retry = response.json()['id']
        assert retry != jid and worker.run_once() == retry
        assert jobs.get(retry)['status'] == 'succeeded'


def test_invalid_output_and_scope(training, as_role, fresh_project):
    with as_role('admin') as c:
        assert c.post(f'/api/workbench/{fresh_project()}/training/check', json=training.plan).status_code == 409
        script = training.folder / 'sdxl_train_network.py'
        script.write_text("""import pathlib,sys
(pathlib.Path(sys.argv[sys.argv.index('--output_dir')+1])/'adapter.safetensors').write_bytes(b'corrupt')""")
        jid = c.post(training.api, json=training.plan).json()['id']
        assert worker.run_once() == jid
        assert jobs.get(jid)['status'] == 'failed'
        assert not list(jobfiles.job_dir(jid).rglob('adapter.safetensors'))
        assert c.post(training.api + f'/{jid}/compare').status_code == 409


def test_link_and_replacement(tmp_path):
    target = tmp_path / 'candidate'
    target.write_bytes(b'1')
    mark = fs.identity(target)
    twin = tmp_path / 'copy'
    os.link(target, twin)
    with pytest.raises(ValueError):
        fs.identity(target)
    twin.unlink()
    with pytest.raises(ValueError), fs.locked(tmp_path, 'candidate', mark):
        pass
    with pytest.raises(ValueError):
        fs.checked(tmp_path, '../file')
    with fs.locked(tmp_path, 'candidate') as (_, _, verify):
        target.rename(twin)
        target.write_bytes(b'2')
        with pytest.raises(ValueError):
            verify()
    assert twin.read_bytes() == b'1'


def test_training_progress_ignores_cache_and_split_bars(monkeypatch):
    from worker_pkg import training as runner

    writes = []
    recorder = SimpleNamespace(splice_progress=lambda jid, wid, pct: writes.append((jid, wid, pct)))
    monkeypatch.setattr(runner, 'jobs', recorder)
    capture = runner._step_progress(19, 'w')
    # Preparation can reach 100% several times before the first optimizer step.
    capture(b'\r100%')
    capture(b'|#####| 7/7\ncaching text: 100%\rsteps:   0%|    | 0/56')
    assert writes == []
    for chunk in (b'\rst', b'eps:   2', b'%| 1/56\rsteps:   2%', b'\nepoch 1/8\r100%|#|',
                  b'\rsteps:  21%| 12/56\rsteps:   9%\rsteps: 123%', b'\rsteps: 100%| 56/56'):
        capture(chunk)
    assert writes == [(19, 'w', .02), (19, 'w', .21), (19, 'w', .98)]


def test_isolated_worker_state():
    import worker_daemon
    import worker_supervisor as sup
    from worker_pkg import process_groups

    root = config.DB_PATH.parent / 'worker-state'
    assert config.WORKER_STATE_DIR == root
    assert worker_daemon.DAEMON_CONFIG == root / 'run/daemon.json'
    assert sup.WORKER_PID == root / 'run/worker.pid'
    assert sup.PID_DIR == root / 'run/workers'
    assert sup.WORKER_LOG == root / 'logs/worker.log'
    assert sup._worker_env()[process_groups.GROUP_DIR_ENV] == str(sup.PID_DIR)
    assert not worker_daemon.load_config()['enabled']


def test_lora_release_with_holdouts(training, as_role, monkeypatch):
    from services.errors import JobInvalid
    from services.jobs_pkg.license_gate import check_model_licenses
    from services.training_pkg import lora_audit as audit

    t = training
    samples = t.plan['samples']
    aid = samples[0]['asset']
    refs = [dict(asset=aid, ref=f'{aid}/hold{i}.png', caption=label)
            for i, label in enumerate(['portrait', 'side', 'smile'])]
    for i, item in enumerate(refs):
        Image.new('RGB', (256, 256), (210, 40*i, 30)).save(config.FILES_DIR / item['ref'])
    with get_conn() as c:
        c.execute('UPDATE asset SET ref_images=? WHERE id=?',
                  (json.dumps([v['ref'] for v in samples + refs]), aid))
    spec = dict(model='b'*64, samples=refs)
    monkeypatch.setattr(audit, 'resolve', lambda key: ('http://127.0.0.1:1', 'mock'))
    def inspect(*args, **kwargs):
        assert not list(t.folder.glob('fv-preview-*'))
        return json.dumps(dict.fromkeys(audit.FIELDS, 'match'))

    monkeypatch.setattr(training_images.vision, 'ollama_vision_chat', inspect)
    real = compare.run_comparison
    seeds = []

    def render_compare(job, folder, run):
        def render(argv):
            request = json.loads((folder / argv[-1]).read_text())
            graph = request['workflow']
            seed = graph['6']['inputs']['seed']
            seeds.append(seed)
            color = ((seed-42)*70, 80, 130) if '2' in graph else (60, 50, 30)
            Image.new('RGB', (256, 256), color).save(request['output'])
        return real(job, folder, render)

    monkeypatch.setattr(compare, 'run_comparison', render_compare)
    with as_role('admin') as c:
        jid = c.post(t.api, json=t.plan).json()['id']
        assert worker.run_once() == jid
        base = t.api + f'/{jid}'
        api = base + '/compare'
        assert c.post(api, json=dict(spec, model='https://example.com')).status_code == 422
        assert c.post(api, json=dict(spec, samples=[samples[0], *refs[1:]])).status_code == 409
        cid = c.post(api, json=spec).json()['id']
        assert c.post(api, json=spec).json()['id'] == cid
        assert c.post(api).status_code == 409
        assert worker.run_once() == cid
        assert seeds == [43, 43, 44, 44, 45, 45]
        task = c.get(t.api).json()['tasks'][0]
        assert task['comparison']['eligible'], task
        url = base + f'/approve/{cid}'
        assert c.post(url+'?tier=release').status_code == 409
        name = c.post(url).json()['name']
        assert c.get(t.api).json()['tasks'][0]['tier'] == 'trial'

        def production(params):
            check_model_licenses(t.project, 'image', 'local', 'comfyui', 'sdxl', params)

        with pytest.raises(JobInvalid, match='试验版'):
            production(dict(lora=name))
        with pytest.raises(JobInvalid, match='试验版'):
            production(dict(workflow_json=json.dumps({'2': dict(inputs=dict(lora_name=name))})))
        assert c.post(base + '/approve/1?tier=release').status_code == 409
        proof = jobfiles.JOBS_DIR / str(cid) / 'outputs/after-3.png'
        before = proof.read_bytes()
        proof.write_bytes(b'changed')
        assert c.post(url+'?tier=release').status_code == 409
        proof.write_bytes(before)
        hold = config.FILES_DIR / refs[-1]['ref']
        before = hold.read_bytes()
        Image.new('RGB', (256, 256), (31, 32, 33)).save(hold)
        assert c.post(url+'?tier=release').status_code == 409
        hold.write_bytes(before)
        assert c.post(url+'?tier=release').json()['name'] == name
        assert c.post(url+'?tier=release').status_code == 200
        task = c.get(t.api).json()['tasks'][0]
        assert task['tier'] == 'release' and task['release_job_id'] == cid
        assert c.post(api).status_code == 409
        with pytest.raises(JobInvalid, match='底模'):
            production(dict(lora=name))
        production(dict(lora=name, checkpoint=train.BASES['noobai-xl']))
        with pytest.raises(JobInvalid):
            production(dict(lora=name, checkpoint='other'))
        (t.folder / name).write_bytes(b'invalid')
        with pytest.raises(JobInvalid):
            production(dict(lora=name))


def test_audit_blocks_copies_and_missing_dimensions(tmp_path, monkeypatch):
    from services.training_pkg import lora_audit as audit

    im = tmp_path / 'a.png'
    Image.new('RGB', (256, 256), 'blue').save(im)
    monkeypatch.setattr(training_images.vision, 'ollama_vision_chat', lambda *a, **kw: '{}')
    report = audit.evaluate(('local', 'mock'), [im], [im]*3, [(im, im)]*3, True)
    review = SimpleNamespace(require_prop=True)
    assert not audit.eligible(report, review)
    assert '疑似复刻训练图' in report['flags'] and '跨提示词画面雷同' in report['flags']
    assert report['rows'][0]['dimensions']['face'] == 'uncertain'
    report['flags'] = []
    assert not audit.eligible(report, review)
    for row in report['rows']:
        row.update(train_mae=20, pair_mae=20, other_mae=20, dimensions=dict.fromkeys(audit.FIELDS, 'match'))
    report['rows'][1]['dimensions']['prop'] = 'mismatch'
    assert not audit.eligible(report, review)
    assert audit.eligible(report, SimpleNamespace(require_prop=False))
    report['rows'][2]['dimensions']['expression'] = 'uncertain'
    assert not audit.eligible(report, SimpleNamespace(require_prop=False))


@pytest.mark.parametrize('init', [None, 'image.png'])
def test_standard_comfy_uses_adapter(init):
    from runners_pkg.comfyui_workflow import _comfyui_workflow_payload
    graph = _comfyui_workflow_payload('hello', dict(lora='test.safetensors', lora_strength=.8), init_filename=init)
    sampler = next(n for n in graph.values() if n['class_type'] == 'KSampler')
    loader = graph[sampler['inputs']['model'][0]]
    assert loader['class_type'] == 'LoraLoaderModelOnly'
    assert loader['inputs']['strength_model'] == .8


def test_diagnosis_splits_crop_sampling_and_training_export(training, as_role, tmp_path):
    t = training
    a, b = t.plan['samples']
    path = config.FILES_DIR / a['ref']
    Image.new('RGB', (520, 520), (80, 80, 80)).save(path)
    crop = dict(a, crop=[0, 0, 256, 256])
    plan = dict(t.plan, samples=[dict(a, repeat=3), crop, dict(b, repeat=2)])
    with as_role('admin') as c:
        url = t.api + '/diagnose'
        report = c.post(url, json=dict(samples=plan['samples'])).json()
        assert report['training']['sources'] == 2 and report['training']['files'] == 3
        assert report['training']['draws'] == 6 and report['shares'][0]['draws'] == 4
        assert report['pairs'][0]['kind'] == '同源裁切'
        assert c.post(url, json=dict(samples=[a, dict(crop, holdout=True)])).json()['pairs'][0]['split']
        assert c.post(url, json=dict(samples=[dict(crop, crop=[0, 0, 256, 521])])).status_code == 409
        assert c.post(t.api, json=dict(t.plan, samples=[dict(a, repeat=11), b])).status_code == 422
        jid = c.post(t.api, json=plan).json()['id']
        cmd = train.command(jobs.get(jid), tmp_path)
        assert cmd[cmd.index('--train_data_dir')+1] == str(tmp_path/'images')
        for i, n in enumerate([3, 1, 2]):
            folder = tmp_path/'images'/f'{n}_subject'
            assert (folder/f'{i:03}.txt').read_text() == 'portrait'
            if i == 1:
                with Image.open(folder/'001.png') as image:
                    assert image.size == (256, 256)
        jobs.request_cancel(jid)


def test_diagnosis_security_drift_and_holdout(training, as_role, fresh_project, monkeypatch):
    from services.training_pkg import dataset_labels as labels
    t = training
    a, b = t.plan['samples']
    url = t.api + '/diagnose'
    samples = [a, dict(b, holdout=True)]
    with as_role('editor') as c:
        assert c.post(url, json=dict(samples=samples)).status_code == 403
    with as_role('admin') as c:
        assert c.post(f'/api/workbench/{fresh_project()}/training/diagnose', json=dict(samples=samples)).status_code == 409
        assert c.post(url, json=dict(samples=[a, dict(b, asset=b['asset']+1)])).status_code == 409
        assert c.post(url, json=dict(samples=samples, model='http://remote')).status_code == 422
        assert c.post(url, json=dict(samples=samples, model='a'*64)).status_code == 409
        assert c.post(url, json=dict(samples=[dict(a, ref='../outside')])).status_code == 409
        with get_conn() as conn:
            conn.execute('UPDATE asset SET appearance_attrs=? WHERE id=?',
                         (json.dumps(dict(outfit='青衫', accessories='左腰佩玉、右腰佩剑')), a['asset']))
        raw = c.post(url, json=dict(samples=samples)).json()
        assert raw['guide']['accessories'] == '左腰佩玉、右腰佩剑'
        assert raw['holdout']['draws'] == 0 and raw['training']['draws'] == 1
        assert raw['pairs'] == [dict(a=0, b=1, kind='构图相近', split=True)]
        assert raw['rows'][0]['tags']['view'] == '待核对'
        proof = raw['rows'][0]['proof']
        assert c.post(url, json=dict(samples=[dict(a, proof=proof, corrections={'view':'other'})])).status_code == 422
        with get_conn() as conn:
            conn.execute('UPDATE asset SET image_purposes=? WHERE id=?',
                         (json.dumps({b['ref']: '侧面90°'}), b['asset']))
        assert any('侧面只在留出' in v for v in c.post(url, json=dict(samples=samples)).json()['tips'])
        one = dict.fromkeys(labels.OPTIONS, '待核对')
        monkeypatch.setattr(training_images, 'resolve', lambda key: ('127.0.0.1', 'test'))
        monkeypatch.setattr(labels, 'inspect', lambda *args: [dict(one, view='左侧'), dict(one, view='正面')])
        obs = c.post(url, json=dict(samples=[a], model='a'*64)).json()['rows'][0]
        assert obs['conflicts'] == ['view'] and obs['tags']['view'] == '待核对'
        updated = dict(a, corrections={'view':'背面'}, observed=obs['observed'], proof=proof)
        fixed = c.post(url, json=dict(samples=[updated], require_prop=False)).json()
        assert fixed['training']['coverage']['view']['背面']['sources'] == 1
        assert fixed['guide'] == {'outfit': '青衫'}
        updated['corrections']['frame'] = '全身'
        assert c.post(url, json=dict(samples=[updated])).json()['guide']['compare'] == [0]
        assert not any('道具' in tip for tip in fixed['tips'])
        Image.new('RGB', (256, 256), (220, 110, 86)).save(config.FILES_DIR/a['ref'])
        assert c.post(url, json=dict(samples=[updated])).status_code == 409


def test_diagnosis_duplicate_and_unobserved(training, as_role):
    t = training
    first = t.plan['samples'][0]
    with as_role('admin') as c:
        url = t.api + '/diagnose'
        r = c.post(url, json=dict(samples=[first, first])).json()
        assert r['pairs'][0]['kind'] == '像素重复'
        assert r['training']['sources'] == 1
        assert c.post(t.api+'/check', json=dict(t.plan, samples=[first, first])).status_code == 409
        r = c.post(url, json=dict(samples=[dict(first, holdout=True)])).json()
        assert r['training']['draws'] == 0 and not r['shares']
        assert c.post(url, json=dict(samples=[dict(first, holdout=True, repeat=2)])).status_code == 422


def test_character_local_labels_and_schema(monkeypatch):
    from services.training_pkg import dataset_labels as labels

    requests = []

    def reply(endpoint, model, images, prompt, deadline, schema):
        assert endpoint == 'http://127.0.0.1' and model == 'local'
        requests.append(images)
        return json.dumps({k: v['enum'][0] for k, v in schema['properties'].items()})

    monkeypatch.setattr(training_images.vision, 'ollama_vision_chat', reply)
    tags = labels.inspect(('http://127.0.0.1', 'local'), Image.new('RGB', (256, 256)))
    assert tags[0] == tags[1] and tags[0]['view'] == '正面'
    assert len(requests) == 2 and requests[0] == requests[1]
    monkeypatch.setattr(training_images.vision, 'ollama_vision_chat', lambda *a, **k: '{}')
    with pytest.raises(ValueError, match='维度'):
        labels.inspect(('http://127.0.0.1', 'local'), Image.new('RGB', (256, 256)))
