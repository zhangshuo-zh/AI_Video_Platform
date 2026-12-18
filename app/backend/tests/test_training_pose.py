"""No inference, real queue and HTTP request preparation using only isolated fixtures."""
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import config
import engine_http_run as http
import worker
from repositories import training_supplements as repo
from repositories.jobs import jobs
from services.training_pkg import local_render, pose_control as pose, sample_fill, training_images
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch, decide, upload


@pytest.fixture
def prepared(training, monkeypatch):
    monkeypatch.setenv('FASTVIDEO_CONTROLNET_DIR', str(training.folder))
    monkeypatch.setattr(local_render, 'endpoint', lambda: 'http://127.0.0.1:1')
    (training.folder / pose.WEIGHT).write_bytes(b'test-weight')
    return training


def image_bytes(color=None, size=(384, 512), fmt='PNG'):
    im = Image.new('RGB', size, color) if color else Image.linear_gradient('L').resize(size)
    dest = io.BytesIO()
    im.save(dest, fmt)
    return dest.getvalue()


def submit(client, t, spec, contents=None):
    return client.post(t.api + '/supplements/depth', data={'spec': json.dumps(spec)},
                       files={'file': ('../../outside.png', contents or image_bytes())})


def test_skeleton_uses_visible_eye_and_points_to_screen_side():
    for side, sign in (('left', -1), ('right', 1)):
        points = pose.KEYPOINTS[side]
        nose, neck = points[:2]
        assert sign * (nose[0] - neck[0]) > 20
        assert sum(p is not None for p in points[14:16]) == 1
        im = pose.skeleton(side)
        assert im.size == (576, 768)
        assert im.getpixel((round(nose[0]*576/352), round(nose[1]*768/470))) == (255, 0, 0)
    assert pose.skeleton('left').tobytes() != pose.skeleton('right').tobytes()
    with pytest.raises(ValueError):
        pose.skeleton('front')


@pytest.mark.parametrize('mode', ['openpose', 'depth', 'combined'])
def test_conditioning_connects_both_branches_and_preserves_adapter(mode):
    plan = SimpleNamespace(base='noobai-xl', resolution=768, seed=3, samples=[SimpleNamespace(caption='profile')])
    g = local_render.graph(plan, 'trial.safetensors')
    pose.apply(g, mode, {key: key+'.png' for key in pose.PRESETS[mode]})
    sampler = g['6']['inputs']
    assert sampler['model'] == ['2', 0] and sampler['seed'] == 3 and sampler['denoise'] == 1
    assert sum(n['class_type'] == 'ControlNetLoader' for n in g.values()) == 1
    pos, neg = sampler['positive'], sampler['negative']
    for name in reversed(pose.PRESETS[mode]):
        assert neg == [pos[0], 1] and pos[1] == 0
        node = g[pos[0]]
        assert node['class_type'] == 'ControlNetApplyAdvanced'
        inputs = node['inputs']
        assert g[inputs['control_net'][0]]['inputs']['type'] == name
        assert g[inputs['image'][0]]['inputs']['image'] == name+'.png'
        assert inputs['vae'] == ['1', 2] and 0 < inputs['strength'] <= 1
        pos, neg = inputs['positive'], inputs['negative']
    assert pos == ['3', 0] and neg == ['4', 0]
    with pytest.raises(ValueError):
        pose.apply(g, mode, {})


@pytest.mark.parametrize('bad', [image_bytes('red'), image_bytes('white'), image_bytes(size=(320, 320)),
                                 image_bytes(fmt='JPEG'), b'not an image'])
def test_depth_rejects_wrong_map(bad):
    with pytest.raises(ValueError):
        pose.depth_map(io.BytesIO(bad))


def test_scope_and_missing_weight_no_persisted_files(prepared, as_role):
    t = prepared
    api = t.api + '/supplements'
    with as_role('admin') as c:
        spec = dict(batch(t), pose='depth')
        assert submit(c, t, dict(spec, slots=['left', 'right'])).status_code == 409
        assert submit(c, t, dict(spec, pose='openpose')).status_code == 409
        assert submit(c, t, dict(spec, slots=['correct'])).status_code == 409
        assert submit(c, t, dict(spec, depth_ref='1/bad.png')).status_code == 409
        assert c.post(api, json=spec).status_code == 409
        assert c.post(api, json=dict(spec, pose='other')).status_code == 422
        assert upload(c, t, spec).status_code == 409
        (t.folder / pose.WEIGHT).unlink()
        result = submit(c, t, spec)
        assert result.status_code == 409 and pose.WEIGHT in result.text
        assert repo.rows(t.project) == [] and not list((config.FILES_DIR / str(t.plan['samples'][0]['asset'])).glob('training-*.png'))


def test_depth_duplicate_rollback_change_and_asset_cleanup(prepared, as_role):
    from services.asset_media import delete_asset
    t = prepared
    with as_role('admin') as c:
        spec = dict(batch(t), pose='depth')
        response = submit(c, t, spec)
        assert response.status_code == 202, response.text
        jid = response.json()['jobs'][0]
        assert submit(c, t, spec).status_code == 409
        row = repo.rows(t.project)[0]
        ref = row['spec']['depth_ref']
        assert ref not in jobs.get(jid)['params_json']
        path = config.FILES_DIR / ref
        assert list(path.parent.glob('training-*.png')) == [path]
        assert repo.files(asset=row['asset_id']) == [ref]
        assert ref not in {r['ref'] for r in c.get(t.api).json()['assets']}
        path.write_bytes(image_bytes('black'))
        assert worker.run_once() == jid and jobs.get(jid)['status'] == 'failed'
        assert decide(c, t, c.get(t.api).json()['supplements'][0], action='reject', note='重做').status_code == 200
        delete_asset(row['asset_id'], [])
        assert not path.exists()


def test_openpose_separate_sides_and_weight_change(prepared, as_role):
    t = prepared
    with as_role('admin') as c:
        r = c.post(t.api+'/supplements', json=dict(batch(t, 'left', 'right'), pose='openpose'))
        assert r.status_code == 202
        a, b = r.json()['jobs']
        rows = repo.rows(t.project)
        assert len({r['spec']['control']['skeleton'] for r in rows}) == 2
        (t.folder / pose.WEIGHT).write_bytes(b'changed')
        assert worker.run_once() == a and jobs.get(a)['status'] == 'failed'
        assert worker.run_once() == b and jobs.get(b)['status'] == 'failed'


def test_combined_candidate_separate_control_uploads_and_review(prepared, as_role, monkeypatch):
    t = prepared
    real = sample_fill.generate
    seen = []

    def simulated(job, folder, run):
        def render(argv):
            request = json.loads(Path(argv[-1]).read_text())
            assert Image.open(request['init_image']).size == pose.SIZE
            workflow = request['workflow']
            assert workflow['6']['inputs']['denoise'] == .82
            assert len(request['control_images']) == 2
            http._upload_controls(request, workflow, request['endpoint'], Path(request['receipt']), {}, 20)
            assert sorted(n['inputs']['image'] for n in workflow.values() if n['class_type'] == 'LoadImage') == [
                '__UPLOADED_IMAGE__', 'saved-control-depth.png', 'saved-control-openpose.png']
            Image.new('RGB', pose.SIZE, 'pink').save(request['output'])
        return real(job, folder, render)

    def uploading(address, path, headers, timeout):
        with path.open('rb') as stream:
            seen.append(training_images.image_digest(training_images.decode(stream)))
        return 'saved-'+path.name

    monkeypatch.setattr(http, '_comfyui_upload_image', uploading)
    monkeypatch.setattr(sample_fill, 'generate', simulated)
    with as_role('admin') as c:
        response = submit(c, t, dict(batch(t, 'right'), pose='combined'))
        assert response.status_code == 202
        jid = response.json()['jobs'][0]
        assert worker.run_once() == jid and jobs.get(jid)['status'] == 'succeeded'
        control = repo.rows(t.project)[0]['spec']['control']
        assert seen == [control['skeleton'], control['depth']]
        row = c.get(t.api).json()['supplements'][0]
        assert row['pose'] == 'combined' and row['status'] == 'pending'
        assert decide(c, t, row).status_code == 200


def test_control_uploads_cannot_redirect_or_reuse_anchor(tmp_path, monkeypatch):
    monkeypatch.setattr(http, '_comfyui_upload_image', lambda *args: pytest.fail('unexpected upload'))
    receipt = tmp_path/'receipt.json'
    flow = {'1': dict(class_type='LoadImage', inputs=dict(image='__CONTROL_depth__'))}
    path = tmp_path/'control-depth.png'
    path.write_bytes(b'example')
    req = dict(control_images=dict(depth=str(path)))
    with pytest.raises(ValueError):
        http._upload_controls(req, flow, 'http://example.org:8000', receipt, {}, 1)
    for paths in (dict(depth=str(tmp_path/'anchor.png')), dict(openpose=str(path)), dict(arbitrary=str(path))):
        with pytest.raises(ValueError):
            http._upload_controls(dict(control_images=paths), flow, 'http://127.0.0.1:8188', receipt, {}, 1)


def test_grid_pairs_and_fixed_opposite_anchor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]/'tools'))
    from training_pose_grid import cases
    rows = list(cases('noobai-xl', None, '{target}, red hair', [22, 23], anchor=True))
    assert len(rows) == len({r['key'] for r in rows}) == 16
    for index in range(0, len(rows), 4):
        group = rows[index:index+4]
        assert {r['mode'] for r in group} == set(pose.PRESETS)
        assert len({r['workflow']['3']['inputs']['text'] for r in group}) == 1
        for row in group:
            g = row['workflow']
            assert g['6']['inputs']['seed'] == row['seed']
            assert row['side'] in g['3']['inputs']['text']
            assert row['side'] not in g['9']['inputs']['image']
            assert g['5']['inputs']['pixels'] == ['10', 0]
            assert g['10']['inputs']['width'] == pose.SIZE[0]
    with pytest.raises(ValueError):
        list(cases('sdxl', '../secret.safetensors', '{side}', [1]))
    with pytest.raises(ValueError):
        list(cases('sdxl', None, 'no placeholder', [1]))


def test_side_control_diagnosis_reports_absence_without_blocking_plain(prepared, as_role):
    t = prepared
    with as_role('admin') as c:
        assert c.post(t.api+'/diagnose', json=batch(t)['dataset']).json()['pose_control']['present']
        (t.folder/pose.WEIGHT).unlink()
        assert not c.post(t.api+'/diagnose', json=batch(t)['dataset']).json()['pose_control']['present']
        assert c.post(t.api+'/supplements', json=batch(t)).status_code == 202


@pytest.mark.parametrize('broken', [False, True])
def test_http_maps_never_replaced_by_anchor_or_silently_ignored(tmp_path, monkeypatch, broken):
    plan = SimpleNamespace(base='noobai-xl', resolution=768, seed=42, samples=[SimpleNamespace(caption='pose')])
    g = local_render.graph(plan)
    local_render.use_reference(g, '__UPLOADED_IMAGE__', .82)
    maps = {k: tmp_path / f'control-{k}.png' for k in pose.PRESETS['combined']}
    pose.apply(g, 'combined', {k: f'__CONTROL_{k}__' for k in maps})
    anchor = tmp_path/'anchor.png'
    anchor.write_bytes(image_bytes('blue'))
    for path in maps.values():
        path.write_bytes(image_bytes())
    calls = []

    def post(req, **kw):
        if req.full_url.endswith('/upload/image'):
            calls.append('upload')
            if broken and len(calls) == 2:
                return io.BytesIO(b'{}')
            return io.BytesIO(json.dumps(dict(name=f'{len(calls)}.png')).encode())
        assert req.full_url.endswith('/prompt')
        prompt = json.loads(req.data)['prompt']
        assert prompt['9']['inputs']['image'] == '3.png'
        assert [n['inputs']['image'] for n in prompt.values() if n['class_type'] == 'LoadImage'] == [
            '3.png', '1.png', '2.png']
        calls.append('prompt')
        return io.BytesIO(b'{"prompt_id":"sample-1"}')

    monkeypatch.setattr(http.safenet, 'safe_urlopen', post)
    req = dict(init_image=str(anchor), control_images={k: str(v) for k, v in maps.items()})
    receipt = tmp_path/'r.json'
    result = http._submit_comfyui(req, g, 'http://127.0.0.1:8188', receipt, {}, 3)
    if broken:
        assert result == 1 and json.loads(receipt.read_text())['error'] == 'comfyui_control_failed'
        assert calls == ['upload']*2
    else:
        assert result[0] == 'sample-1' and calls == ['upload']*3 + ['prompt']
