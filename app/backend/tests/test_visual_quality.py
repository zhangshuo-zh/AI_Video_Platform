"""真实成片取帧，模型边界用受控的结构化回执。真实权重通过隔离浏览器另验。"""
import base64
import json
from io import BytesIO

import pytest
from PIL import Image

from composition import quality, visual_inference, visual_plan, visual_report
from repositories.compositions import compositions
from services import vision_ollama
from services.asset_vision_transport import _VisionError
from tests.test_composition_quality import _report, ffmpeg
from tests.test_composition_quality import cut as cut
from tests.test_production_handoffs import board


def _shot(seq, assets, transition="cut", ms=2000):
    return {"seq": seq, "transition": transition, "duration_ms": ms, "continuity_assets": assets}


def test_隔镜道具合并登记形态过滤与叠化采样():
    a = {"id": 1, "name": "琴盒", "kind": "prop"}
    b = {"id": 2, "name": "阿雨", "kind": "character"}
    c = {"id": 3, "name": "提灯", "kind": "prop"}
    shots = [_shot(6, [a, b, c]), _shot(7, [dict(a, id=5), b], "crossfade"),
             _shot(10, [a, c, dict(b, variants=[{"id": 41}])])]
    groups = visual_plan.plan({"shots": shots}, {"duration_ms": 5700, "fps": 24})
    repeat, = [g for g in groups if g["kind"] == "return"]
    assert repeat["shots"] == [6, 10] and repeat["props"] == ["琴盒", "提灯"]
    assert repeat["checks"] == ["prop"]
    pair, = [g for g in groups if g["kind"] == "cut"]
    assert pair["checks"] == ["face", "outfit", "motion"]
    assert pair["times_ms"][1] < 1700 and pair["times_ms"][2] > 2000
    assert not pair["props"] and pair["shots"] == [6, 7]
    assert all(len(set(g["times_ms"])) == 4 and g["times_ms"] == sorted(g["times_ms"]) for g in groups)


def test_静态预演不推断动作且极短镜头不可跨界取帧():
    metrics = {"duration_ms": 2000, "fps": 24}
    assert not visual_plan.plan({"shots": [_shot(1, [], ms=200)]}, metrics)
    assert not visual_plan.plan({"shots": [_shot(1, [])], "mode": "animatic"}, metrics)
    group, = visual_plan.plan({"shots": [_shot(3, [], "fade_black")]}, metrics)
    assert group["checks"] == ["motion"] and 350 < min(group["times_ms"]) < max(group["times_ms"]) < 1650


@pytest.mark.parametrize("value", [None, [], {}, {"state": "unclear", "frame": 3, "evidence": "用实际观察替代此说明"},
                                    {"state": "risk", "frame": 7, "evidence": "图1"},
                                    {"state": "ok", "frame": 1, "evidence": "无事"},
                                    {"state": "clear", "frame": True, "evidence": "不清"},
                                    {"state": "risk", "frame": 1, "evidence": " "},
                                    {"state": "risk", "frame": 1, "evidence": "bearer abc"},
                                    {"state": "clear", "frame": 1, "evidence": "ok", "job_id": 7}])
def test_坏回执不可算作完成(value):
    with pytest.raises(_VisionError):
        visual_inference.parse(json.dumps({"face": value}), ["face"])


def test_跨镜只引用前半组或多件道具只说一件都不能记为正常():
    group = dict(kind="cut", props=["琴盒", "马灯"], people=["男人"])
    items = {
        "face": dict(state="clear", frame=1, evidence="图1和图2脸部一致"),
        "prop": dict(state="clear", frame=3, evidence="图2和图3的琴盒位置一致"),
        "motion": dict(state="risk", frame=3, evidence="图3和图4出现持物手切换"),
        "outfit": dict(state="risk", frame=3, evidence="图2是蓝衬衣，图3换了花纹"),
    }
    visual_inference.verify_evidence(items, group)
    assert [x["state"] for x in items.values()] == ["unclear", "unclear", "unclear", "risk"]
    assert "前后镜" in items["face"]["evidence"] and "全部登记对象" in items["prop"]["evidence"]
    items["prop"].update(state="clear", evidence="图2中琴盒与马灯位置同图3")
    visual_inference.verify_evidence(items, group)
    assert items["prop"]["state"] == "clear"


def test_不能用剧情推测未入镜的道具或从背影确认五官():
    items = {
        "prop": dict(state="clear", frame=2, evidence="图2中琴盒可见，图3中琴盒未出现在画面内，但根据前后镜逻辑可确认其位置。"),
        "face": dict(state="clear", frame=1, evidence="图1正面可见，图3中背影无面部细节，但轮廓一致。"),
        "outfit": dict(state="clear", frame=2, evidence="图2和图3风衣版型未出现变化"),
    }
    visual_inference.verify_evidence(items, dict(kind="cut", props=["琴盒"], people=["男人"]))
    assert [x["state"] for x in items.values()] == ["unclear", "unclear", "clear"]
    assert all(len(x["evidence"]) <= 140 for x in items.values())


def test_证据先于结论且定位引用帧():
    schema = visual_inference._schema(["outfit"])
    assert list(schema["properties"]["outfit"]["properties"]) == ["evidence", "frame", "state"]
    group = dict(kind="cut", props=[], people=["男人"])
    items = {"outfit": dict(state="clear", frame=1, evidence="图2和图3中衣服主色与版型变化明显")}
    visual_inference.verify_evidence(items, group)
    assert items["outfit"]["state"] == "unclear"
    items = {"outfit": dict(state="risk", frame=1, evidence="图2中蓝色外套，图3中为浅灰色")}
    visual_inference.verify_evidence(items, group)
    assert items["outfit"]["frame"] == 3
    group = dict(kind="shot", props=["马灯", "琴盒"], people=[])
    items = {"motion": dict(state="clear", frame=3, evidence="动作连贯性存在矛盾。"),
             "prop": dict(state="risk", frame=4, evidence="第三、四张图展示琴盒特写。未见马灯。")}
    visual_inference.verify_evidence(items, group)
    assert items["motion"]["state"] == items["prop"]["state"] == "unclear"
    items = {"motion": dict(state="clear", frame=2, evidence="动作不存在矛盾"),
             "prop": dict(state="risk", frame=4, evidence="无遮挡，突然未见马灯，原位置空了。")}
    visual_inference.verify_evidence(items, group)
    assert items["motion"]["state"] == "clear" and items["prop"]["state"] == "risk"


def test_视觉检查不访问外部实例云端标签及停用模型(monkeypatch):
    calls = []
    endpoints = ["https://example.org", "http://192.168.1.9", "http://localhost.example.org",
                 "http://127.0.0.1:3333/test", "http://127.0.0.1:11434"]
    monkeypatch.setattr(vision_ollama.engine_instances, "instances", lambda: [
        dict(engine_code="ollama", endpoint=u, enabled=True) for u in endpoints])
    monkeypatch.setattr(vision_ollama.model_center, "registrations", lambda: [
        dict(capability="text", backend="local", provider="ollama", model_code="qwen3-vl:2b", enabled=0)])

    def tags(url, **kwargs):
        calls.append(url)
        return {"models": [dict(name=name, digest="f"*64, size=100) for name in
                           ("qwen3-vl:2b", "qwen3-vl:4b", "qwen3:8b", "qwen3-vl:cloud")] +
                          [dict(name="llava", size=10, digest="b"*64, remote_host="example.org")]}

    monkeypatch.setattr(vision_ollama, "_request", tags)
    assert list(vision_ollama.local_vision_models().values()) == [(endpoints[-1], "qwen3-vl:4b")]
    assert calls == [endpoints[-1] + "/api/tags"]


@pytest.fixture
def local(monkeypatch):
    calls = []
    monkeypatch.setattr(vision_ollama, "local_vision_models", lambda: {"b"*64: ("http://127.0.0.1:11434", "llava")})

    def chat(url, body, **kwargs):
        assert kwargs["direct"] is True
        if url.endswith("/api/show"):
            return {"capabilities": ["vision"]}
        assert url == "http://127.0.0.1:11434/api/chat"
        assert body["format"]["required"] == ["motion"] and body["think"] is False
        assert body["options"]["num_ctx"] == 8192
        message, = body["messages"]
        assert len(message["images"]) == 4
        for value in message["images"]:
            image = Image.open(BytesIO(base64.b64decode(value)))
            assert image.format == "JPEG" and max(image.size) <= 640
        calls.append(url)
        item = {"state": "risk" if len(calls) == 1 else "unclear", "frame": 3, "evidence": "图2到图3动作待复核"}
        return dict(done=True, model="llava", message=dict(content=json.dumps({"motion": item})))

    monkeypatch.setattr(vision_ollama, "_request", chat)
    return calls


@ffmpeg
def test_实际取帧疑点进入待办技术复检保留同组重测替换(cut, local, as_role):
    c, pid, eid, comp, url, _, _ = cut
    endpoint = url + "/visual"
    assert c.get(endpoint).status_code == 409
    tech = _report(c.post(url))
    plan = c.get(endpoint).json()
    group, = plan["groups"]
    assert plan["token"] == tech["token"] and not local
    payload = dict(key=group["key"], model_key=plan["models"][0]["key"], token=plan["token"])
    assert as_role("viewer").post(endpoint, json=payload).status_code == 403
    assert as_role("outsider").post(endpoint, json=payload).status_code == 404
    assert c.post(endpoint, json=dict(payload, key="1-99")).status_code == 422
    assert c.post(endpoint, json=dict(payload, model_key="a"*64)).status_code == 409
    report = _report(c.post(endpoint, json=payload))
    assert report["warnings"] == tech["warnings"]+1 and report["visual"]["risks"] == 1
    assert report["findings"][-1]["start_ms"] == group["times_ms"][2]
    assert report["findings"][-1]["shots"] == [1]
    assert "images" not in json.dumps(report)
    assert c.post(endpoint, json=payload).status_code == 409 and len(local) == 1
    assert c.post(url + "/confirm", json=dict(token=tech["token"], reason="旧版")).status_code == 409
    assert str(report["warnings"])+" 项提示" in board(c, pid, eid)["handoffs"][0]["note"]
    again = _report(c.post(url))
    assert again["visual"] == report["visual"] and again["warnings"] == report["warnings"]
    confirmed = _report(c.post(url + "/confirm", json=dict(token=again["token"], reason="留黑")))
    changed = _report(c.post(endpoint, json=dict(payload, token=confirmed["token"])))
    assert not changed["confirmed_at"] and changed["warnings"] == tech["warnings"]
    assert len(changed["visual"]["groups"]) == 1 and changed["visual"]["unclear"] == 1
    assert not changed["visual"]["risks"] and len(local) == 2
    assert compositions.get(comp["id"])["quality_warnings"] == tech["warnings"]


@ffmpeg
def test_模型中断或换片不覆盖原报告(cut, local, monkeypatch):
    c, _, _, _, url, path, _ = cut
    tech = _report(c.post(url))
    payload = dict(key="1-1", model_key="b"*64, token=tech["token"])
    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", lambda *a, **kw: "{}")
    assert c.post(url+"/visual", json=payload).status_code == 502
    assert tech == _report(c.get(url))
    old = path.read_bytes()

    def swapped(*args, **kwargs):
        path.write_bytes(b"changed")
        return '{"motion":{"frame":1,"state":"clear","evidence":"图一稳定"}}'

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", swapped)
    assert c.post(url+"/visual", json=payload).status_code == 409
    path.write_bytes(old)
    assert tech == _report(c.get(url))


def test_无资产权限不含模型原话或复核理由():
    view = {"report": {"visual": {"groups": ["琴盒"]}, "reason": "琴盒可用",
                       "findings": [{"section": "visual", "detail": "琴盒没了", "start_ms": 2}]}}
    assert "琴盒" not in str(visual_report.redact(view))
    assert view["report"]["visual_restricted"] and view["report"]["findings"][0]["start_ms"] == 2

@ffmpeg
def test_只有合并视觉结果后才截断时仍能查看并重查已有组(cut, local, monkeypatch):
    c, _, _, _, url, _, _ = cut
    original = quality._inspect

    def full(row, path):
        report = original(row, path)
        report["findings"] = [{"section": "picture"}] * 200
        report["warnings"] = 200
        return report

    monkeypatch.setattr(quality, "_inspect", full)
    tech = _report(c.post(url))
    payload = dict(key="1-1", model_key="b"*64, token=tech["token"])
    first = _report(c.post(url+"/visual", json=payload))
    assert first["truncated"] and first["warnings"] == 201
    assert c.get(url+"/visual").json()["max_groups"] == 200
    again = _report(c.post(url+"/visual", json=dict(payload, token=first["token"])))
    assert not again["truncated"] and again["warnings"] == 200 and len(local) == 2


def test_视觉质检仅对千问三视觉模板预填结构化响应():
    def chat(url, body, **kwargs):
        user, prefill = body["messages"]
        assert user["images"] == ["frame"] and prefill == {"role": "assistant", "content": "JSON:\n"}
        return dict(done=True, model="qwen3-vl:4b", message={"content": "{}"})

    assert vision_ollama.ollama_vision_chat("http://127.0.0.1:11434", "qwen3-vl:4b", ["frame"], "检查",
                                          200, schema={"type": "object"}, request=chat) == "{}"


@pytest.mark.parametrize("metadata", [
    {"capabilities": ["completion"]}, {"capabilities": ["vision"], "remote_host": "example.org"}, {},
])
def test_确认本机视觉能力之前不发送任何帧(monkeypatch, metadata):
    urls = []
    monkeypatch.setattr(vision_ollama, "local_vision_models", lambda: {"abc": ("http://127.0.0.1:11434", "llava")})

    def show(url, **kwargs):
        assert kwargs["body"] == {"model": "llava"} and kwargs["direct"]
        urls.append(url)
        return metadata

    monkeypatch.setattr(vision_ollama, "_request", show)
    with pytest.raises(_VisionError):
        vision_ollama.checked_local_vision("abc", 100)
    assert urls == ["http://127.0.0.1:11434/api/show"]


def test_本机视觉请求禁代理且不跟随重定向():
    import safenet
    import urllib.request

    opener = safenet.opener_without_redirects(direct=True)
    assert not any(isinstance(h, urllib.request.ProxyHandler) and h.proxies for h in opener.handlers)
    assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in opener.handlers)
    assert any(isinstance(h, urllib.request.HTTPRedirectHandler) for h in opener.handlers)
