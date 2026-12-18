"""局部质检只用所选对象及两处成片证据，不替换全帧，也不推断动作。"""
import base64
import json
import subprocess
import time
from copy import deepcopy
from io import BytesIO

import pytest
from PIL import Image
from pydantic import ValidationError

from composition import visual_regions as vr, visual_report
from composition.visual_frames import extract_frame
from config import FFMPEG_BIN
from services import vision_ollama
from services.asset_vision_transport import _VisionError
from tests.test_composition_quality import _report, ffmpeg
from tests.test_visual_references import linked as linked


def _request(aid=1):
    return dict(asset_id=aid, left=dict(frame=2, box=[0, 0, 500, 500]),
                right=dict(frame=4, box=[500, 500, 1000, 1000]))


@pytest.mark.parametrize("bad", [[1, 2, 3], [0, 0, 59, 1000], [700, 0, 500, 500], [1, 1, 1001, 900],
                                 [-1, 25, 500, 500], [True, 0, 400, 700], [0.1, 0, 1000, 999]])
def test_局部边界必须为有面积的整数矩形(bad):
    config = _request()
    config["left"]["box"] = bad
    with pytest.raises(ValidationError):
        vr.Region(**config)


def test_不接受外部画面和任意时间或同侧帧():
    for key, value in (("url", "file:///x"), ("time", 123), ("frame", 3), ("frame", True)):
        config = _request()
        config["left"][key] = value
        with pytest.raises(ValidationError):
            vr.Region(**config)


@ffmpeg
def test_原生分辨率按边界裁切再缩小(tmp_path):
    path = tmp_path/"marker.mp4"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                    "color=red:s=1280x720:r=8:d=1,drawbox=x=640:y=360:w=640:h=360:color=blue:t=fill",
                    "-c:v", "libx264", str(path)], check=True)
    deadline = time.monotonic()+15
    frames = [Image.open(BytesIO(base64.b64decode(extract_frame(path, 200, deadline, w["box"]))))
              for w in (_request()["left"], _request()["right"])]
    assert all(i.size == (640, 360) for i in frames)
    assert frames[0].getpixel((300, 200))[0] > 210 and frames[1].getpixel((300, 200))[2] > 210


def _answer(**kwargs):
    return dict(left="红色细长物体", right="深色方盒", reference="黑色方盒",
                reason="形状明显不同", at="left", state="risk") | kwargs


def test_字段与图号封闭_不得加入动作或将参考图当剧情():
    def parse(**changes):
        return vr._parse(json.dumps({"prop": _answer(**changes)}), vr._schema(["prop"], True), vr.Region(**_request()))
    assert parse()["prop"]["frame"] == 2
    assert parse(at="right")["prop"]["frame"] == 4
    assert parse(reason="成片图3的物品不同")["prop"]["state"] == "unclear"
    assert parse(left="未拍到", right="看不清")["prop"]["state"] == "unclear"
    assert parse(left="参考图显示黑色方箱")["prop"]["state"] == "unclear"
    assert parse(reference="同上")["prop"]["state"] == "unclear"
    for change in (dict(at="reference"), dict(at=3), dict(state="ok"), dict(reason="太"*38),
                   dict(reference=None), dict(motion="动作"), dict(reason="bearer abc")):
        with pytest.raises(_VisionError):
            parse(**change)
    answer = json.dumps({"prop": _answer()})
    for invalid in (answer.replace('"risk"', '"risk", "state":"clear"'),
                    answer.replace('"risk"', '"risk", "state":"risk"'),
                    json.dumps({"prop": _answer(left="bearer secret")}).replace("bearer", r"be\u0061rer")):
        with pytest.raises(_VisionError):
            vr._parse(invalid, vr._schema(["prop"], True), vr.Region(**_request()))
    schema = vr._schema(["face", "outfit"], False)
    value = _answer(state="clear", left="帽子和深色上衣", right="背影穿深色上衣", reason="衣服相同")
    del value["reference"]
    result = vr._parse(json.dumps({"face": value, "outfit": value}), schema, vr.Region(**_request()))
    assert result["face"]["state"] == "unclear" and result["outfit"]["state"] == "clear"


@ffmpeg
def test_全帧和局部独立保存_跨资产越权与重复提示防护(linked, monkeypatch):
    c, url, payload, _ = linked
    api = url+"/visual"
    plan = c.get(api).json()["groups"][0]
    assert "targets" not in plan and len(plan["subjects"]) == 2
    actor, prop = c.get(api+"/references/1-1").json()["images"]
    payload.update(region=_request(prop["asset_id"]), reference_keys=[prop["key"]])
    calls = []

    def chat(endpoint, name, frames, instruction, deadline, schema):
        calls.append(len(frames))
        assert len(frames) == 3 and schema["required"] == ["prop"]
        assert prop["name"] not in instruction and prop["purpose"] not in instruction
        assert prop["name"] in vr._instruction(prop, [])
        assert all(Image.open(BytesIO(base64.b64decode(x))).size == (320, 180) for x in frames[:2])
        return json.dumps({"prop": _answer()})

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    for bad in [dict(region=_request(8888888)), dict(reference_keys=[actor["key"]]),
                dict(reference_keys=[actor["key"], prop["key"]])]:
        assert c.post(api, json=payload | bad).status_code == 422
    assert not calls
    report = _report(c.post(api, json=payload))
    visual = report["visual"]
    assert not visual["groups"] and visual["risks"] == 1 and len(visual["regions"]) == 1
    local, = visual["regions"]
    assert local["region"] == payload["region"] and local["subject"]["id"] == prop["asset_id"]
    finding, = [f for f in report["findings"] if f["section"] == "visual"]
    assert finding["region_asset_id"] == prop["asset_id"] and finding["start_ms"] == local["times_ms"][1]
    assert c.post(api, json=payload).status_code == 409 and calls == [3]
    payload["token"] = report["token"]
    payload["region"]["left"]["frame"] = 1
    again = _report(c.post(api, json=payload))
    assert len(again["visual"]["regions"]) == 1
    assert again["visual"]["regions"][0]["items"]["prop"]["frame"] == 1
    assert _report(c.post(url))["visual"] == again["visual"]
    redacted = json.dumps(visual_report.redact({"report": deepcopy(again)}), ensure_ascii=False)
    assert "region_asset_id" not in redacted and "箱子" not in redacted and '"box"' not in redacted
    assert '"image"' not in json.dumps(local)
    full = {k: v for k, v in local.items() if k not in ("region", "subject")}
    full["references"] = []
    both = visual_report.combine(report, visual, full)
    assert len(both["visual"]["groups"]) == len(both["visual"]["regions"]) == 1
    for state in ("risk", "unclear", "clear"):
        revised = deepcopy(local)
        revised["items"]["prop"]["state"] = state
        merged = visual_report.combine(both, both["visual"], revised)
        assert merged["warnings"] == both["warnings"] == report["warnings"]
        assert merged["visual"]["risks"] == 1 and not merged["visual"]["unclear"]
        assert merged["visual"]["groups"] == [full]
