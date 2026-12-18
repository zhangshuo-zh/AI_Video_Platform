"""复核优先级和原始证据独立，按版、模型、参考图、对象与维度隔离。"""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from composition import visual_feedback as fb, visual_fusion as vf, visual_report
from composition.service import CompositionInvalid
from services import vision_ollama
from tests.test_composition_binding import _render
from tests.test_composition_quality import _report, ffmpeg
from tests.test_visual_fusion import _four, _sample
from tests.test_visual_references import linked as linked
from tests.test_visual_regions import _answer, _request


def _visual(crop="clear", full="risk", four="clear", change=None):
    roi = _sample("character", crop)
    wide = _sample("character", full, full=True)
    anchor = _four(_sample("character", four))
    if change:
        change(roi, wide, anchor)
    return visual_report.combine(dict(warnings=0, errors=0, metrics={}, findings=[]),
                                 dict(total=1, groups=[anchor], regions=[wide]), roi)["visual"]


def _note(visual, code="face", verdict="angle", calibrate=True):
    return fb.record(visual, SimpleNamespace(key="1-2", asset_id=8, code=code, verdict=verdict, calibrate=calibrate), 5)


def test_校准只减低优先级且不改原始结论():
    previous = _note(_visual("risk", "clear"))
    current = _visual()
    original = deepcopy(current)
    result = fb.queue(current, previous, 3)
    assert result["spot"] == result["pending"] == 1
    assert result["items"][0]["source"] == {"version": 3, "key": "1-2"}
    assert current == original and current["unclear"] == 2
    assert not fb.queue(current, _note(previous, calibrate=False))["spot"]
    assert not fb.queue(current, _note(previous, verdict="undo", calibrate=False))["spot"]
    for reason in ("reference", "issue", "occluded", "angle"):
        status = fb.queue(_note(current, verdict=reason, calibrate=False), previous)["items"][0]["status"]
        assert status == {"issue": "risk", "angle": "reviewed"}.get(reason, "pending")
    assert fb.queue(_note(current, verdict="issue", calibrate=False), previous)["pending"] == 1


@pytest.mark.parametrize("field", ["model", "model_key", "sha256", "variant_id", "id", "blocked", "box", "text"])
def test_不完整或对象模型形态不同不能降级(field):
    def change(a, b, c):
        for sample in (a, b, c):
            if field in ("model", "model_key"):
                sample[field] = "other"
            if field in ("sha256", "variant_id"):
                sample["references"][0][field] = "other"
            if field == "id":
                sample["references"][0]["asset_id"] = 10
                if "subject" in sample:
                    sample["subject"]["id"] = sample["region"]["asset_id"] = 10
                else:
                    sample["subject_ids"] = {"character": [10]}
        if field == "blocked":
            c["items"]["face"]["evidence"] = "帽檐遮住五官"
        if field == "box":
            a["region"]["left"]["box"] = vf.FULL
        if field == "text":
            a["items"]["face"]["evidence"] = "图2「平顶帽」图4「礼帽」 帽型明显不同"
    assert not fb.queue(_visual(change=change), _note(_visual()))["spot"]


@pytest.mark.parametrize("states", [("risk", "risk", "clear"), ("risk", "clear", "clear"),
                                    ("clear", "risk", "risk"), ("clear", "risk", "unclear"),
                                    ("unclear", "risk", "clear")])
def test_局部独报双报警和四帧异常不降级(states):
    assert not fb.queue(_visual(*states), _note(_visual()))["spot"]


def test_同范围反例阻断_重取证后反馈失效():
    prior = _note(_visual())
    for reason in ("issue", "reference", "occluded", "undo"):
        with pytest.raises(CompositionInvalid):
            _note(prior, verdict=reason)
    other = _visual()
    for sample in other["groups"]+other["regions"]+other["fusion"]:
        sample["key"] = "2-3"
    other["regions"][0]["other_view"]["key"] = "2-3"
    for key in ("groups", "regions", "fusion"):
        prior[key].extend(other[key])
    assert fb.queue(other, prior)["spot"] == 1
    prior = fb.record(prior, SimpleNamespace(key="2-3", asset_id=8, code="face", verdict="issue", calibrate=False), 2)
    assert not fb.queue(other, prior)["spot"]
    prior["regions"][1]["checked_at"] = "新回执"
    assert fb.queue(other, prior)["spot"] == 1
    prior["groups"][0]["checked_at"] = "另一次复查"
    assert not fb.queue(other, prior)["spot"]


@ffmpeg
def test_逐项反馈写回撤销和确认保护(linked, monkeypatch, as_role):
    c, url, base, _ = linked
    api = url+"/visual"
    actor, prop = c.get(api+"/references/1-1").json()["images"]
    calls = []

    def chat(*args, **kwargs):
        calls.append(1)
        return json.dumps({"prop": _answer(state="clear", reason="形状一致")})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    report = _report(c.post(api, json=dict(base, reference_keys=[prop["key"]], region=_request(prop["asset_id"]))))
    path = api+"/feedback"
    body = dict(token=report["token"], key="1-1", asset_id=prop["asset_id"], code="prop", verdict="issue")
    for bad in (dict(asset_id=actor["asset_id"]), dict(code="face"), dict(calibrate=True), dict(verdict="undo"),
                dict(verdict="angle", calibrate=True), dict(asset_id=True), dict(by=8), dict(verdict="pass")):
        assert c.post(path, json=body | bad).status_code == 422
    hit = _report(c.post(path, json=body))
    assert hit["warnings"] == report["warnings"]+1
    assert hit["checked_at"] == report["checked_at"] and hit["token"] != body["token"]
    assert hit["visual"]["review"]["risk"] == 1
    assert "人工确认异常" in hit["findings"][-1]["detail"]
    assert c.post(path, json=body).status_code == 409
    assert _report(c.get(url)) == hit and _report(c.post(url))["visual"] == hit["visual"]
    after = _report(c.get(url))
    undo = _report(c.post(path, json=body | dict(token=after["token"], verdict="undo")))
    assert undo["visual"] == report["visual"] and undo["warnings"] == report["warnings"]
    hit = _report(c.post(path, json=body | dict(token=undo["token"])))
    _report(c.post(url+"/confirm", json=dict(token=hit["token"], reason="审核人已另行处理")))
    assert c.post(path, json=body | dict(token=hit["token"], verdict="undo")).status_code == 409
    assert len(calls) == 1
    assert "visual" not in visual_report.redact({"report": hit})["report"]
    assert as_role("viewer").post(path, json=body).status_code == 403


@ffmpeg
def test_前版授权校准后下一版可抽看_撤回重新排队(linked, monkeypatch):
    c, url, base, _ = linked
    src = c.get(url).json()
    made = c.post(f"/api/projects/{src['project_id']}/compositions",
                  json={"episode_id": src["episode_id"], "fps": 24, "width": 640, "height": 360,
                        "crf": 21}).json()
    _render(made)
    target = f"/api/compositions/{made['id']}/quality"
    assert made["id"] != src["composition_id"] and made["version"] == src["version"]+1
    _report(c.post(target))
    calls = []

    def chat(endpoint, name, frames, instruction, deadline, schema):
        calls.append(1)
        if len(frames) == 5:
            return json.dumps({k: dict(frame=2, state="clear", evidence="图1与图2衣帽一致",
                                       **({"ref_A": "黄色外衣"} if k in ("face", "outfit") else {}))
                               for k in schema["required"]})
        risk = len(calls) in (3, 5)
        return json.dumps({k: _answer(state="risk" if risk else "clear", reason="帽型不同" if risk else "帽型相同")
                           for k in schema["required"]})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    for uri in (url, target):
        actor = c.get(uri+"/visual/references/1-1").json()["images"][0]
        roi = _request(actor["asset_id"])
        full = deepcopy(roi)
        for side in vf.SIDES:
            full[side]["box"] = vf.FULL
        report = _report(c.get(uri))
        for region in (None, full, roi):
            report = _report(c.post(uri+"/visual", json=dict(base, token=report["token"], region=region,
                                                             reference_keys=[actor["key"]])))
        assert report["visual"]["review"]["pending"] == 2
    feedback = url+"/visual/feedback"
    payload = dict(token=_report(c.get(url))["token"], key="1-1", code="face", asset_id=actor["asset_id"],
                   verdict="angle", calibrate=True)
    first = _report(c.post(feedback, json=payload))
    later = _report(c.get(target))
    assert later["visual"]["review"]["spot"] == 1 and later["token"] == report["token"]
    _report(c.post(feedback, json=dict(payload, token=first["token"], verdict="undo", calibrate=False)))
    assert _report(c.get(target)) == report and len(calls) == 6
