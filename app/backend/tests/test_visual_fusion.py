"""多视角保留、矛盾降级和有界补查。不依赖本机安装视觉模型。"""
import json
from copy import deepcopy

import pytest

from composition import visual_fusion as vf
from composition import visual_report
from services import vision_ollama
from tests.test_composition_quality import _report, ffmpeg
from tests.test_visual_references import linked as linked
from tests.test_visual_regions import _answer, _request


def _sample(kind="prop", state="risk", full=False):
    subject = dict(id=8, kind=kind, name="核对对象")
    ref = dict(kind=kind, asset_id=8, key="a"*64, sha256="f"*64)
    region = _request(8)
    if full:
        for side in ("left", "right"):
            region[side]["box"] = [0, 0, 1000, 1000]
    return dict(key="1-2", shots=[1, 2], kind="cut", subject=subject, references=[ref], model="test",
                times_ms=[50, 100, 150, 200], model_key="d"*64, region=region, elapsed_ms=80,
                items={k: dict(state=state, frame=4 if full else 2, evidence="外形有变化")
                       for k in (["prop"] if kind == "prop" else ["face", "outfit"])})


def _four(sample):
    group = deepcopy(sample)
    del group["region"]
    s = group.pop("subject")
    group["subject_ids"] = {s["kind"]: [s["id"]]}
    return group


@pytest.mark.parametrize("text,expected", [
    ("图2「拿着一把剑」图4「金属长剑」参照「空剑鞘」 颜色相似", True),
    ("图2「金色表盘」图4「金色表盘」参照「黑色皮箱」 零件相近", True),
    ("图2「手持小提琴盒」图4「琴盒」参照「长盒」 无明显差异", False),
    ("图2「长笛」图4「长笛」参照「金属长笛」 外形一致", False),
    ("图2「蓝色」图4「红色」 颜色明显不同", True),
    ("图2「蓝色」图4「蓝色」 颜色不存在冲突", False),
    ("图2「蓝色」图4「蓝色」 图案为", True),
    ("图2「同一扇门」图4「门外侧」 未发现明显差异", False),
    ("图2「手表」图4「手腕」 手表样式存在明显矛盾", True),
    ("自由文本没有可靠的字段", False),
])
def test_自相矛盾只提示不能直接生成风险(text, expected):
    sample = _sample(state="clear", full=True)
    sample["items"]["prop"]["evidence"] = text
    assert vf.needs_crop(sample) is expected
    d = vf.fuse(sample)["items"]["prop"]
    assert d["conflict"] is expected and d["state"] == ("unclear" if expected else "clear")


def test_同对象双视角不递归且无顺序依赖():
    crop, full = _sample(state="clear"), _sample(full=True)
    last = vf.retain(full, crop)
    for i in range(10):
        last = vf.retain(last, crop if i % 2 else full)
        assert "other_view" not in last["other_view"]
        assert vf.fuse(last) == vf.fuse(vf.retain(crop, full))
    report = dict(warnings=2, errors=0, metrics={}, findings=[], visual=dict(total=1, groups=[]))
    merged = visual_report.combine(report, report["visual"], last["other_view"])
    merged = visual_report.combine(merged, merged["visual"], last)
    assert merged["warnings"] == 3
    finding, = merged["findings"]
    assert finding["region_view"] == "full" and finding["start_ms"] == 200
    assert visual_report.combine(merged, merged["visual"]) == merged
    redacted = json.dumps(visual_report.redact({"report": merged}), ensure_ascii=False)
    assert "region_view" not in redacted and "核对对象" not in redacted and "fusion" not in redacted


@pytest.mark.parametrize("change", ["model_key", "shots", "times_ms", "asset_id", "sha256", "key", "frame"])
def test_不同依据不保留旧视角(change):
    crop, full = _sample(state="clear"), _sample(full=True)
    if change == "frame":
        full["region"]["left"]["frame"] = 1
    elif change == "asset_id":
        full["region"]["asset_id"] = 9
    elif change in ("sha256", "key"):
        full["references"][0][change] = "b"*64
    else:
        full[change] = None
    assert vf.retain(full, crop) == crop


def test_四帧带图角色分歧须人工回看_不以两份同帧结果当多数票():
    crop, full = _sample("character"), _sample("character", full=True)
    both = vf.retain(crop, full)
    group = _four(_sample("character", "clear"))
    outcome = vf.fuse(both, group)["items"]
    assert all(d["state"] == "unclear" and d["conflict"] for d in outcome.values())
    report = dict(warnings=0, errors=0, metrics={}, findings=[])
    merged = visual_report.combine(report, dict(total=1, groups=[group]), both)
    assert not merged["warnings"] and merged["visual"]["unclear"] == 2
    for invalid in (dict(subject_ids={"character": [8, 9]}), dict(references=[]), dict(model_key="z")):
        assert vf.fuse(both, group | invalid)["items"]["face"]["state"] == "risk"
    group["items"]["face"]["state"] = "risk"
    assert vf.fuse(both, group)["items"]["face"]["source"] == "four"


def test_全幅无异常但局部报警时保留分歧_矛盾全幅不压过局部():
    full, crop = _sample(state="clear", full=True), _sample()
    first = vf.fuse(vf.retain(full, crop))["items"]["prop"]
    assert first["state"] == "unclear" and first["conflict"]
    full["items"]["prop"]["observations"] = _answer(left="拿着手机", reference="皮质收纳袋")
    second = vf.fuse(vf.retain(full, crop))["items"]["prop"]
    assert second["state"] == "risk" and second["source"] == "crop"
    assert second["frame"] == 2 and second["contradictions"]["full"]


@ffmpeg
def test_按需检查先存全幅_补查失败保留_复用不清复核(linked, monkeypatch):
    c, url, base, _ = linked
    api = url + "/visual"
    actor, prop = c.get(api + "/references/1-1").json()["images"]
    payload = dict(base, adaptive="start", region=_request(prop["asset_id"]), reference_keys=[prop["key"]])
    calls = []

    def chat(endpoint, name, frames, instruction, deadline, schema):
        calls.append(len(frames))
        if len(calls) == 2:
            return "{}"
        return json.dumps({"prop": _answer(state="clear", left="长剑", right="长剑", reference="深色剑鞘",
                                          reason="颜色相近") if len(calls)==1 else _answer(at="right")})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    for changes in [dict(region=None), dict(reference_keys=[]), dict(adaptive="all"),
                    dict(region=_request(actor["asset_id"]), reference_keys=[actor["key"]])]:
        assert c.post(api, json=payload | changes).status_code == 422
    assert c.post(api, json=payload | dict(adaptive="supplement")).status_code == 409
    assert not calls
    first = c.post(api, json=payload).json()
    assert first["adaptive"]["action"] == "full" and first["adaptive"]["next"] == "supplement"
    result = first["report"]["visual"]
    assert not result["risks"] and result["unclear"] == 1 and not result["groups"]
    assert c.post(api, json=payload).status_code == 409
    payload.update(token=first["report"]["token"])
    assert c.post(api, json=payload | dict(adaptive="supplement")).status_code == 502
    assert c.get(url).json()["report"] == first["report"]
    second = c.post(api, json=payload).json()
    assert second["adaptive"]["action"] == "crop" and second["adaptive"]["next"] is None
    assert second["report"]["visual"]["risks"] == 1
    finding, = [f for f in second["report"]["findings"] if f["section"] == "visual"]
    assert finding["region_view"] == "crop"
    confirmed = _report(c.post(url+"/confirm", json=dict(token=second["report"]["token"], reason="已查阅")))
    payload.update(token=confirmed["token"])
    reuse = c.post(api, json=payload).json()
    assert reuse["adaptive"] == dict(action="reuse", next=None, elapsed_ms=0)
    assert reuse["report"] == confirmed and confirmed["confirmed_at"]
    assert c.post(api, json=payload | dict(adaptive="supplement")).status_code == 409
    assert calls == [3, 3, 3]


@ffmpeg
def test_结论完整不补查_换帧不复用(linked, monkeypatch):
    c, url, base, _ = linked
    api = url + "/visual"
    _, prop = c.get(api + "/references/1-1").json()["images"]
    payload = dict(base, adaptive="start", region=_request(prop["asset_id"]), reference_keys=[prop["key"]])
    calls = []

    def chat(*args, **kwargs):
        calls.append(True)
        return json.dumps({"prop": _answer()})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    for frame, action in [(2, "full"), (2, "reuse"), (1, "full")]:
        payload["region"]["left"]["frame"] = frame
        result = c.post(api, json=payload).json()
        assert result["adaptive"]["action"] == action and result["adaptive"]["next"] is None
        payload.update(token=result["report"]["token"])
    assert len(calls) == 2
