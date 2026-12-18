"""独立看片标签、相同分母与去重费用。用真实 HTTP 权限和合成版本验证样本隔离。"""
import json
from copy import deepcopy

import pytest

from composition import visual_evaluation as ev, visual_fusion as fusion
from composition.service import CompositionInvalid
from repositories import visual_samples
from services import vision_ollama
from tests.test_composition_quality import _report, ffmpeg
from tests.test_visual_feedback import _note, _visual
from tests.test_visual_fusion import _sample
from tests.test_visual_references import linked as linked
from tests.test_visual_regions import _answer, _request


def _entry(visual, code="face", truth="clear", previous=None):
    frozen = ev.capture(visual, "1-2", 8, code, "a"*64, previous, 1)
    return dict(truth=truth, **ev.evaluate_sample(frozen, code))


def test_同一回执跨检查项只算一次且标签不能改写预测():
    visual = _visual()
    a, b = _entry(visual), _entry(visual, "outfit", "risk")
    items = [a, b]
    assert _entry(_note(visual, verdict="issue", calibrate=False)) == a
    assert _entry(_note(visual)) == a
    assert _entry(visual, truth="risk")["predictions"] == a["predictions"]
    assert ev.compare(items, True)["common_count"] == 2
    full = ev.score(items, "full")
    assert full["hit"] == full["false_alarm"] == full["calls"] == 1
    assert full["elapsed_ms"] == 80 and full["review"] == 2
    merged = ev.score(items, "fusion")
    assert merged["calls"] == 3 and merged["elapsed_ms"] == 240 and merged["pending"] == 2
    assert merged["positive_unresolved"] == 1 and merged["missed"] == 0 and merged["recall"] == 0
    assert ev.score(items, "economy")["missed"] == 1
    assert ev.score(items, "economy")["calls"] == 1


def test_校准只参考前版且抽看未计为检出或通过():
    row = _entry(_visual(), truth="risk", previous=_note(_visual()))
    result = ev.score([row], "calibrated")
    assert result["positive_unresolved"] == result["spot"] == 1
    assert result["hit"] == result["review"] == result["missed"] == 0
    assert ev.score([row], "fusion")["pending"] == 1
    assert result["false_positive_rate"] is None


def test_难判不进入检出和误报分母():
    r = _entry(_visual(), truth="unclear")
    a, b = ev.score([r], "full"), ev.score([r], "crop")
    assert a["unknown"] == a["unsupported_alert"] == b["unsafe_clear"] == 1
    assert a["recall"] is a["false_positive_rate"] is None
    assert ev.score([], "calibrated")["calls"] == 0
    assert ev.compare([], True)["common_count"] == 0


@pytest.mark.parametrize("state,required", [("risk", 1), ("clear", 1), ("unclear", 2)])
def test_道具按需不能偷看未选局部(state, required):
    full = _sample(state=state, full=True)
    saved = fusion.retain(_sample(), full)
    data = dict(groups=[], regions=[saved])
    r = _entry(data, "prop")
    assert ev.score([r], "economy")["calls"] == required
    if state == "clear":
        assert r["predictions"]["economy"]["state"] == "clear"
        assert r["predictions"]["fusion"]["state"] == "unclear"
    assert ev.compare([r], True)["items"] == []
    assert ev.score([r], "four")["skipped"] == 1
    missing = _entry(dict(groups=[], regions=[full]), "prop")
    assert ("economy" in missing["predictions"]) == (required == 1)
    assert "crop" not in missing["predictions"] and "union" not in missing["predictions"]


def test_错配四帧与局部不能混入同一策略():
    visual = _visual()
    visual["groups"][0]["model_key"] = "different"
    result = _entry(visual)
    assert "four" not in result["receipts"] and "economy" not in result["predictions"]
    with pytest.raises(CompositionInvalid):
        _entry(visual, "prop")
    copy = deepcopy(visual)
    copy["regions"][0]["other_view"]["references"][0]["key"] = "different"
    assert len(_entry(copy)["receipts"]) == 1


@ffmpeg
def test_项目样本独立保存不污染报告并拒绝重复和越权(linked, monkeypatch, as_role, fresh_project):
    c, url, body, _ = linked
    api = url+"/visual"
    prop = c.get(api+"/references/1-1").json()["images"][1]
    calls = []

    def chat(*args, **kwargs):
        calls.append(True)
        return json.dumps({"prop": _answer()})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    report = _report(c.post(api, json=dict(body, region=_request(prop["asset_id"]), reference_keys=[prop["key"]])))
    project = c.get(url).json()["project_id"]
    path = f"/api/projects/{project}/quality/samples"
    add = api+"/samples"
    item = dict(token=report["token"], key="1-1", asset_id=prop["asset_id"], code="prop", category="damage", truth="risk")
    for changes in [dict(truth="pass"), dict(asset_id=True), dict(code="face"), dict(category="wardrobe"),
                    dict(predictions={}), dict(key="2-2"), dict(asset_id=876543)]:
        assert c.post(add, json=item | changes).status_code == 422
    assert c.post(add, json=item | dict(token="0"*32)).status_code == 409
    entry = c.post(add, json=item)
    assert entry.status_code == 200, entry.text
    sample_id = entry.json()["id"]
    assert c.post(add, json=item | dict(truth="clear")).status_code == 409
    assert _report(c.get(url)) == report
    assert not c.get(path+"?common=true").json()["items"]
    assert c.get(path+"?category=general").json()["count"] == 0
    assert c.get(path+"?code=face").json()["count"] == 0
    assert c.get(path+"?model_key="+"a"*64).json()["count"] == 0
    assert c.get(path+"?code=no").status_code == 422
    data = c.get(path).json()
    assert data["items"][0]["truth"] == "risk" and data["count"] == 1 and "token" not in json.dumps(data)
    assert len(calls) == 1
    changed = _report(c.post(url))
    assert changed["token"] != item["token"] and c.get(path).json() == data
    other = fresh_project("editor")
    assert not visual_samples.remove(other, sample_id)
    assert not visual_samples.samples(other)
    assert c.delete(path+"/"+str(sample_id)).status_code == 200
    assert c.delete(path+"/"+str(sample_id)).status_code == 404
    assert not c.get(path).json()["items"] and _report(c.get(url)) == changed
    assert as_role("viewer").post(add, json=item).status_code == 403
