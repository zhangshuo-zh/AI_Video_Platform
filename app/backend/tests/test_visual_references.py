"""成片参考图只从冻结镜头指向的当前资产收集，按版本令牌与图片摘要复核。"""
import base64
import hashlib
import json
from io import BytesIO

import pytest
from PIL import Image

from composition import visual_inference, visual_references as vr, visual_report
from composition.service import CompositionConflict, CompositionInvalid
from config import FILES_DIR
from db import transaction
from repositories.content import assets, variants
from schemas.assets import AssetImagePurposeIn
from services import asset_media, vision_ollama
from services.asset_vision_transport import _VisionError
from tests.test_composition_binding import _render
from tests.test_composition_quality import _report, ffmpeg
from tests.test_m3_features import _make_approved_video
from tests.test_production import _episode, _shot, people_id


def _add(aid, color, purpose="", vid=None):
    data = BytesIO()
    Image.new("RGB", (880, 350), color).save(data, "PNG")
    data.seek(0)
    row = (asset_media.upload_asset_image(aid, data, "image/png") if vid is None
           else asset_media.upload_variant_image(vid, aid, data, "image/png"))
    path = row.ref_images[-1]
    if purpose:
        asset_media.set_image_purpose(aid, AssetImagePurposeIn(path=path, purpose=purpose, variant_id=vid))
    return path


def _new(pid, name="主角", kind="character"):
    with transaction():
        aid = assets.create(pid, kind, name, "", "")["id"]
    return dict(id=aid, name=name, kind=kind, variants=[])


def _group(*targets, key="1-1"):
    return dict(key=key, targets=targets)


def test_按用途排序与隔离同名对象拒绝跨项目路径(fresh_project):
    pid = fresh_project()
    own = _new(pid)
    other = _new(fresh_project())
    shared = _new(None, "公用道具", "prop")
    _add(own["id"], "white", "面部特写")
    front = _add(own["id"], "blue", "封面定妆")
    foreign = _add(other["id"], "red")
    _add(shared["id"], "black", "正面全貌")
    group = _group(own, other, shared)
    reply = vr.preview_group(pid, group)
    assert [r["purpose"] for r in reply["images"]] == ["封面定妆", "正面全貌", "面部特写"]
    first = reply["images"][0]
    assert first["sha256"] == hashlib.sha256((FILES_DIR/front).read_bytes()).hexdigest()
    assert Image.open(BytesIO(base64.b64decode(first["image"]))).width == 320
    assert not vr.preview_group(pid, _group(dict(own, name="已改名")))["images"]
    with pytest.raises(CompositionConflict):
        vr.resolve(pid, _group(own, key="2-2"), [first["key"]])
    with transaction() as conn:
        conn.execute("UPDATE asset SET ref_images=? WHERE id=?", (json.dumps([foreign, "../no.png"]), own["id"]))
    assert not vr.preview_group(pid, _group(own))["images"]


def test_指定形态不可借用母图或其他形态(fresh_project):
    pid = fresh_project()
    a = _new(pid)
    b = _new(pid, "另一个人")
    _add(a["id"], "green")
    with transaction():
        v, wrong = [variants.create(asset_id=x["id"], variant_type="outfit", name="雨衣")["id"] for x in (a, b)]
    _add(b["id"], "blue", vid=wrong)
    a["variants"] = [dict(id=v, name="雨衣"), dict(id=wrong, name="雨衣")]
    assert not vr.preview_group(pid, _group(a))["images"]
    _add(a["id"], "yellow", vid=v)
    only, = vr.preview_group(pid, _group(a))["images"]
    assert only["variant_id"] == v and only["variant"] == "雨衣"
    a["variants"][0]["name"] = "旧雨衣"
    assert not vr.preview_group(pid, _group(a))["images"]


def test_过期衍生图与损坏图片不参与(fresh_project):
    pid = fresh_project()
    a = _new(pid)
    front = _add(a["id"], "red", "封面定妆")
    derived = _add(a["id"], "yellow", "三视图")
    with transaction() as conn:
        conn.execute("UPDATE asset SET image_lineage_json=? WHERE id=?",
                     (json.dumps({derived: {"parent_path": front, "parent_sha256": "0"*64}}), a["id"]))
    first, = vr.preview_group(pid, _group(a))["images"]
    assert first["purpose"] == "封面定妆"
    (FILES_DIR/front).write_bytes(b"invalid")
    assert vr.preview_group(pid, _group(a)) == {"images": [], "unavailable": 1, "maximum": 2}


def test_不同资产的相同内容也不能重复发送(fresh_project):
    pid = fresh_project()
    a = _new(pid)
    b = _new(pid, "箱子", "prop")
    for target in (a, b):
        _add(target["id"], "yellow")
    g = _group(a, b)
    keys = [r["key"] for r in vr.preview_group(pid, g)["images"]]
    assert len(set(keys)) == 2
    for selected in (keys, keys[:1]*2, keys*2):
        with pytest.raises(CompositionInvalid):
            vr.resolve(pid, g, selected)


def test_错引对象的证据不足动作仍只比较成片():
    items = {key: dict(state="risk", evidence="图2与图3和参B不一致", frame=3)
             for key in ("face", "outfit", "motion", "prop")}
    visual_inference._verify_references(items, [{"kind": "character"}, {"kind": "prop"}])
    assert [item["state"] for item in items.values()] == ["unclear", "unclear", "unclear", "risk"]


def test_同类两张需完整比对且允许常见图号写法():
    items = {"face": dict(state="clear", evidence="参考图 A、参B和图1的礼帽一致"),
             "outfit": dict(state="clear", evidence="参A和图1的翻领一致"),
             "prop": dict(state="risk", evidence="参B和图2的伞不一致"),
             "motion": dict(state="clear", evidence="图1到图2抬手动作连续")}
    visual_inference._verify_references(items, [{"kind": "character"}]*2)
    assert [item["state"] for item in items.values()] == ["clear", "unclear", "unclear", "clear"]


@pytest.fixture
def linked(as_role, fresh_project, clean_queue, monkeypatch):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    actor = _new(pid)
    prop = _new(pid, "箱子", "prop")
    photo = _add(actor["id"], "yellow", "封面定妆")
    _add(prop["id"], "red", "正面全貌")
    sid = _shot(c, eid, asset_ids=[actor["id"], prop["id"]])["id"]
    _make_approved_video(pid, eid, sid, people_id(c), "black", seconds=2)
    comp = c.post(f"/api/projects/{pid}/compositions",
                  json={"episode_id": eid, "fps": 24, "width": 640, "height": 360}).json()
    _render(comp)
    url = f"/api/compositions/{comp['id']}/quality"
    tech = _report(c.post(url))
    monkeypatch.setattr(vision_ollama, "checked_local_vision", lambda *a: ("http://127.0.0.1:11434", "llava"))
    return c, url, dict(token=tech["token"], key="1-1", model_key="b"*64), FILES_DIR/photo


def _response(with_refs):
    items = {k: dict(state="risk" if k == "prop" and not with_refs else "clear", frame=2,
                     evidence="图1到图2比较") for k in ("face", "outfit", "prop", "motion")}
    if with_refs:  # 测试用例按道具在前、人物在后提交。
        items["prop"]["ref_A"] = "深红色长箱"
        items["face"]["ref_B"] = "黄色帽子"
        items["outfit"]["ref_B"] = "深色夹克"
    return json.dumps(items)


def test_把第五第六张参考图当成成片动作或道具证据时交给人工():
    refs = [{"kind": "character"}, {"kind": "prop"}]
    items = {"motion": dict(state="risk", evidence="前四图持琴，成片图5-6中改为背琴盒"),
             "outfit": dict(state="clear", evidence="参A「蓝色衣领」。成片第六帧也穿蓝衣"),
             "prop": dict(state="risk", evidence="参B「金属方扣」。成片图5-6显示琴盒"),
             "face": dict(state="clear", evidence="参A「扁帽」。图1-4的帽型与参考图5匹配")}
    visual_inference._verify_references(items, refs)
    assert [i["state"] for i in items.values()] == ["unclear", "unclear", "unclear", "clear"]
    motion = dict(state="clear", evidence="图2与图3动作一致，仅图5视角变化")
    visual_inference._verify_references({"motion": motion}, refs)
    assert motion["state"] == "unclear"


def test_参考特征与成片证据分开约束():
    refs = [{"kind": "character"}, {"kind": "prop"}]
    fields = visual_inference._schema(["face", "outfit", "prop", "motion"], refs)["properties"]
    assert fields["face"]["required"] == fields["outfit"]["required"] == ["ref_A", "evidence", "frame", "state"]
    assert fields["prop"]["required"] == ["ref_B", "evidence", "frame", "state"]
    assert fields["motion"]["required"] == ["evidence", "frame", "state"]
    value = dict(ref_A="灰色扁帽", state="clear", frame=3, evidence="图2和图3的帽型相同")

    def parse(**changes):
        return visual_inference.parse(json.dumps({"face": {**value, **changes}}), ["face"], refs)["face"]

    assert parse() == dict(evidence="参A「灰色扁帽」。图2和图3的帽型相同", state="clear", frame=3)
    for bad in ("一致", "无法辨认", "图3中有帽子"):
        assert parse(ref_A=bad)["state"] == "unclear"
    for change in (dict(ref_A=""), dict(ref_A="图"*29), dict(ref_B="另一个人")):
        with pytest.raises(_VisionError):
            parse(**change)
    with pytest.raises(_VisionError):
        visual_inference.parse(json.dumps({"face": value}), ["face"], refs[:1]*2)


@ffmpeg
def test_两图对照保留另一模式且不重复提示(linked, as_role, monkeypatch):
    c, url, data, _ = linked
    preview = url + "/visual/references/1-1"
    assert as_role("outsider").get(preview).status_code == 404
    assert c.get(url+"/visual/references/2-2").status_code == 422
    r = c.get(preview)
    assert "no-store" in r.headers["cache-control"] and r.json()["token"] == data["token"]
    keys = [item["key"] for item in r.json()["images"]]
    assert len(keys) == 2 and ".png" not in r.text
    for invalid in ({"reference_keys": keys*2}, {"reference_keys": ["../x"]}, {"images": ["x"]}):
        assert c.post(url+"/visual", json={**data, **invalid}).status_code == 422
    assert c.post(url+"/visual", json=dict(data, reference_keys=keys[:1]*2)).status_code == 422
    assert c.post(url+"/visual", json=dict(data, reference_keys=["e"*64])).status_code == 409
    calls = []

    def chat(uri, body, **kwargs):
        msg = body["messages"][0]
        images = msg["images"]
        calls.append(len(images))
        if len(images) > 4:
            assert body["options"]["num_ctx"] >= 10240
            assert "参A" in msg["content"] and ".png" not in msg["content"]
            red, yellow = [Image.open(BytesIO(base64.b64decode(v))) for v in images[4:]]
            assert red.width == yellow.width == 640 and red.getpixel((0, 0))[1] < yellow.getpixel((0, 0))[1]
        return dict(done=True, model="llava", message=dict(content=_response(len(images) > 4)))

    monkeypatch.setattr(vision_ollama, "_request", chat)
    for selected in ([], keys[::-1], keys[::-1], []):
        report = _report(c.post(url+"/visual", json=dict(data, reference_keys=selected)))
        data["token"] = report["token"]
        group, = report["visual"]["groups"]
        assert [r["key"] for r in group["references"]] == selected
        assert report["visual"]["risks"] == int(not selected)
        assert '"image"' not in json.dumps(report) and ".png" not in json.dumps(report)
        if len(calls) > 1:
            other = group["comparison"]
            assert bool(other["references"]) != bool(selected) and "comparison" not in other
    assert calls == [4, 6, 6, 4]
    recheck = _report(c.post(url))
    assert recheck["visual"] == report["visual"] and recheck["warnings"] == report["warnings"]
    redacted = visual_report.redact({"report": recheck})
    assert "封面定妆" not in str(redacted) and "comparison" not in str(redacted)


@ffmpeg
@pytest.mark.parametrize("during", [False, True])
def test_同一路径换图必须重选且保留原报告(linked, monkeypatch, during):
    c, url, data, path = linked
    original = _report(c.get(url))
    preview = url + "/visual/references/1-1"
    key = c.get(preview).json()["images"][0]["key"]
    raw = path.read_bytes()
    called = []

    def swap():
        Image.new("RGB", (880, 350), "purple").save(path, "PNG")

    def chat(*args, **kwargs):
        called.append(True)
        swap()
        result = json.loads(_response(False))
        result["face"]["ref_A"] = "宽檐帽"
        result["outfit"]["ref_A"] = "长风衣"
        return json.dumps(result)

    monkeypatch.setattr(vision_ollama, "ollama_vision_chat", chat)
    if not during:
        swap()
    assert c.post(url+"/visual", json=dict(data, reference_keys=[key])).status_code == 409
    assert bool(called) == during and raw != path.read_bytes()
    assert original == _report(c.get(url))
    assert c.get(preview).json()["images"][0]["key"] != key
