"""Profile generation, one-image evidence and manual sign-off in an isolated project."""
import json
from pathlib import Path

from PIL import Image, ImageOps
import pytest

from repositories.jobs import jobs
from services.training_pkg import character_constraints as cc, profile_plan, profile_review, profile_shape, training_images
from tests.test_training_identity import nodes, ready as ready
from tests.test_training_pose import image_bytes, prepared as prepared, submit
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch, decide, upload

ATTR = dict(trigger='sample', face='young man', hair='red hair', garment='green robe', crown='jade crown',
            sword='jade hilt dark scabbard', hip='right')
OBS = dict(people='one', view='right', body='right', sword='belt', contact='visible', parts='both')


def test_script_is_paired_and_reuses_the_profile_recipe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / 'tools'))
    from training_character_grid import paired
    a = cc.Attributes(**ATTR)
    rows = list(paired('noobai-xl', 'trial.safetensors', a, [88, 89]))
    assert len({x['key'] for x in rows}) == 20
    for r in rows:
        g = r['workflow']
        assert g['6']['inputs']['seed'] == r['seed']
        assert g['2']['inputs']['strength_model'] == g['2']['inputs']['strength_clip'] == .8
        assert r['side'] in g['3']['inputs']['text']
        refs = nodes(g, 'IPAdapterAdvanced')
        assert [x['weight'] for x in refs] == {'head': [.25], 'dual': [.25, .25]}.get(r['mode'], [])
        if r['mode'] in ('depth', 'head', 'dual'):
            assert nodes(g, 'LoadImage')[0]['image'] == 'depth-' + r['side'] + '.png'
            assert nodes(g, 'ControlNetApplyAdvanced')[0]['strength'] == .8
        else:
            assert not nodes(g, 'LoadImage')
    for name, seeds in [('../x.safetensors', [1]), ('a.safetensors', [1, 1]), ('a.safetensors', [-1])]:
        with pytest.raises(ValueError):
            list(paired('sdxl', name, a, seeds))


def test_visible_hip_conditioning_precedes_depth_and_keeps_clip_and_negative():
    a = cc.Attributes(**ATTR, focus=True)
    with pytest.raises(ValueError, match='远侧'):
        cc.snapshot(a, 'left')
    g = profile_plan.workflow('noobai-xl', 'item.safetensors', a, 0, 'right', 'dual')
    control = nodes(g, 'ControlNetApplyAdvanced')[0]
    assert g[control['positive'][0]]['class_type'] == 'ConditioningCombine'
    assert control['negative'] == ['4', 0] and g['6']['inputs']['negative'][1] == 1
    assert g['6']['inputs']['seed'] == 0
    assert nodes(g, 'CLIPTextEncode')[-1]['clip'] == ['2', 1]
    assert 'jade hilt' in nodes(g, 'CLIPTextEncode')[-1]['text']
    assert len({r['x'] for r in nodes(g, 'MaskComposite')}) == 3
    frozen = cc.snapshot(a, 'right')
    with pytest.raises(ValueError, match='变更'):
        cc.apply(g, dict(frozen, negative=''), 'right')
    with pytest.raises(ValueError):
        cc.Attributes(**dict(ATTR, face='man, facing left:2'))


@pytest.mark.parametrize(('change', 'expected'), [
    ({}, ('match', 'match', 'match')),
    ({'people': 'multiple'}, ('mismatch', 'uncertain', 'uncertain')),
    ({'people': 'none'}, ('mismatch', 'uncertain', 'uncertain')),
    ({'people': 'unknown'}, ('uncertain', 'uncertain', 'uncertain')),
    ({'body': 'left'}, ('match', 'uncertain', 'uncertain')),
    ({'view': 'left', 'body': 'left'}, ('match', 'mismatch', 'uncertain')),
    ({'view': 'front'}, ('match', 'mismatch', 'uncertain')),
    ({'sword': 'hand'}, ('match', 'match', 'mismatch')),
    ({'sword': 'floating'}, ('match', 'match', 'mismatch')),
    ({'sword': 'absent'}, ('match', 'match', 'mismatch')),
    ({'sword': 'multiple'}, ('match', 'match', 'mismatch')),
    ({'sword': 'hidden'}, ('match', 'match', 'uncertain')),
    ({'contact': 'hidden'}, ('match', 'match', 'uncertain')),
    ({'parts': 'partial'}, ('match', 'match', 'uncertain')),
])
def test_evidence(change, expected):
    result = profile_review.verdict(dict(OBS, **change), 'right', 'right')
    assert tuple(result['checks'].values()) == expected
    dims = dict(pose='mismatch', prop='uncertain')
    profile_review.merge(dims, result)
    assert dims['pose'] == 'mismatch' and dims['prop'] != 'match'


def test_far_hip_and_shape_conflict_never_clear():
    assert profile_review.verdict(OBS, 'right', 'left')['checks']['mount'] == 'mismatch'
    assert profile_review.verdict(dict(OBS, sword='absent'), 'right', 'left')['checks']['mount'] == 'uncertain'
    control = Image.new('RGB', (576, 768), 'black')
    control.paste('white', (96, 60, 261, 700))
    assert profile_shape.alignment(control, control)['iou'] == 1
    assert profile_shape.alignment(Image.new('RGB', (128, 128)), control) is None
    assert profile_shape.alignment(Image.new('RGB', (576, 768)), control) is None
    report = profile_review.verdict(OBS, 'right', 'right')
    profile_review.align(report, ImageOps.mirror(control), control)
    assert report['shape']['mirror'] == 1 and report['shape']['iou'] == 0
    assert report['checks'] == dict(people='match', direction='uncertain', mount='uncertain')


def test_side_supplement_frozen_and_guarded(ready, as_role):
    t = ready
    with as_role('admin') as c:
        spec = dict(t.spec, identity=dict(t.spec['identity'], mode='light'), attributes=ATTR)
        for change in [dict(identity=None), dict(pose='combined'), dict(slots=['front']), dict(prompt='other')]:
            assert submit(c, t, dict(spec, **change)).status_code == 409
        assert submit(c, t, dict(spec, attributes=dict(ATTR, focus=True))).status_code == 409
        jid = submit(c, t, spec).json()['jobs'][0]
        entry = json.loads(jobs.get(jid)['params_json'])['spec']
        assert not entry['constraints']['near'] and 'far hip' in entry['positive']
        assert entry['identity']['strengths'] == dict(portrait=.25, detail=.25)


def test_side_inspection_cannot_skip_checks_or_mix_images(training, as_role, monkeypatch):
    t = training
    calls = []
    monkeypatch.setattr(training_images, 'resolve', lambda _: ('loopback', 'fixture'))

    def infer(address, images, instruction, fields, deadline):
        calls.append(images)
        if len(images) == 2:
            return dict.fromkeys(fields, 'match')
        assert 'young man' not in instruction
        return dict(OBS, people='multiple')

    monkeypatch.setattr(training_images, 'recognize', infer)
    with as_role('admin') as c:
        assert upload(c, t, dict(batch(t, 'right'), attributes=ATTR)).status_code == 201
        row = c.get(t.api).json()['supplements'][0]
        assert row['constraints']['attributes']['hip'] == 'right'
        url = t.api + f"/supplements/{row['id']}/inspect"
        report = c.post(url, json=dict(model='a'*64, proof=row['proof'])).json()
        assert calls[1] == [calls[0][1]]
        assert report['special']['checks']['people'] == report['dimensions']['pose'] == 'mismatch'
        assert decide(c, t, row, note='checked').status_code == 409
        keys = ['people', 'direction', 'mount']
        assert decide(c, t, row, profile_checked=keys).status_code == 409
        assert decide(c, t, row, profile_checked=keys, proof='c'*64, note='checked').status_code == 409
        assert decide(c, t, row, action='reject', note='双人').status_code == 200


def test_temporary_single_image_and_workflow_api(training, as_role, monkeypatch):
    t = training
    monkeypatch.setattr(training_images, 'resolve', lambda _: ('loopback', 'fixture'))
    monkeypatch.setattr(training_images, 'recognize', lambda *args: OBS)
    with as_role('admin') as c:
        url = t.api + '/profile-review'
        fields = dict(model='a'*64, hip='right', side='right')
        files = dict(file=('demo.png', image_bytes('white')))
        result = c.post(url, files=files, data=fields)
        assert result.status_code == 200
        assert len(result.json()['proof']) == 64
        assert c.post(url, files=files, data=dict(fields, side='front')).status_code == 422
        assert c.post(url, files=files, data=dict(fields, model='localhost')).status_code == 422
        assert c.post(url, files=dict(files, depth=('map.png', image_bytes('red'))), data=fields).status_code == 409
        result = c.post(url, files=dict(files, depth=('map.png', image_bytes())), data=fields).json()
        assert len(result['depth_proof']) == 64
        assert c.get(t.api).json()['supplements'] == []
        params = dict(seed=5, side='right', attributes=ATTR)
        url = t.api + '/222/profile-workflow?step=200'
        assert c.post(url, json=params).status_code == 409
        monkeypatch.setattr(profile_plan.lora_training, 'candidate', lambda *args:
                            (dict(params_json=json.dumps(dict(plan=t.plan))), None, 'a'*64))
        result = c.post(url, json=params).json()
        assert result['inputs'] == ['depth-right.png', 'portrait.png'] and result['step'] == 200
        assert c.post(url, json=dict(params, seed=True)).status_code == 422
        assert c.post(url, json=dict(params, adapter='foreign')).status_code == 422
