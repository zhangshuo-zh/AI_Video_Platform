"""《雨夜旧码头》交付版页面、原版接口及可选同帧参考图对照。仅由隔离验收入口调用。"""
import json
from pathlib import Path

import production_browser_check as bc

_REFERENCE_GROUPS = ("6-10", "6-7", "7-8", "8-8", "6-6")


def _register_refs(folder: Path, timeline):
    from schemas.assets import AssetImagePurposeIn
    from services.asset_media import set_image_purpose, upload_asset_image

    refs = timeline["shots"][5]["continuity_assets"]
    for name, kind, source, purpose in (
        ("男人", "character", "07.png", "封面定妆"),
        ("黑色长条琴盒", "prop", "10.png", "材质细节"),
    ):
        aid, = [a["id"] for a in refs if (a["name"], a["kind"]) == (name, kind)]
        with (folder / source).open("rb") as file:
            asset = upload_asset_image(aid, file, "image/png")
        set_image_purpose(aid, AssetImagePurposeIn(path=asset.ref_images[-1], purpose=purpose))


def _verify(current, key, model, selected):
    result, = [g for g in current["report"]["visual"]["groups"] if g["key"] == key]
    assert result["model"] == model["name"] and result["model_key"] == model["key"]
    assert [r["key"] for r in result["references"]] == selected
    if selected:
        other = result["comparison"]
        assert not other["references"] and other["model_key"] == result["model_key"]
        assert other["key"] == key and other["times_ms"] == result["times_ms"]
        assert other["items"].keys() == result["items"].keys()
    print("本机视觉抽检", current["version"], key, len(selected), result["elapsed_ms"], result["items"], flush=True)
    return result


def check_visual(c, token, output, current_id, cid, first, visual_port, visual_model, visual_references,
                 wait, click, fill, screen, visual_regions=False):
    from repositories.engine_instances import engine_instances

    endpoint = f"http://127.0.0.1:{visual_port}"
    if not engine_instances.find("ollama", endpoint):
        engine_instances.create({"engine_code": "ollama", "endpoint": endpoint, "display_name": "本机视觉验收"})
    uri = f"/api/compositions/{current_id}"
    if visual_references:
        _register_refs(visual_references, bc.api(uri, token)["timeline"])
    click("[data-vq-open]")
    wait("!!q('[data-vq-model]')", "本机视觉模型", 15)
    plan = bc.api(uri+"/quality/visual", token)
    model, = [m for m in plan["models"] if m["name"] == visual_model and m["port"] == visual_port]
    fill("[data-vq-model]", model["key"], "change")
    if visual_regions == "adaptive":
        from journey_fusion import check_fusion
        return check_fusion(c, token, output, uri, cid, first, model, wait, click, fill, screen)
    if visual_regions:
        from journey_regions import check_regions
        return check_regions(c, token, output, uri, cid, first, model, wait, click, fill, screen, visual_regions)
    for key in (_REFERENCE_GROUPS if visual_references else ("6-10", "6-7", "7-8", "9-10", "10-10")):
        fill("[data-vq-select]", key, "change")
        wait(f"""q('[data-vq-select]').value==='{key}' && qa('.vq-strip img').length===4""", "逐组核对取帧")
        for assisted in ([False, True] if visual_references else [False]):
            selected = []
            if assisted:
                count = 2 if key == "6-6" else 1
                wait(f"""qa('[data-vr-key]').length==={count} && qa('.vr-card img').every(i=>i.naturalWidth>0)""",
                     "核对角色与道具参考图", 15)
                selected = c.eval("qa('[data-vr-key]').map(input=>{input.click();return input.dataset.vrKey})")
                assert not c.eval("visible(q('[data-vq-batch]'))")
            click("[data-vq-run]")
            wait("visible(q('[data-vq-run]'))", "完成视觉推理", 165)
            current = bc.api(uri+"/quality", token)
            if not c.eval("q('.vq-message').innerText.includes('本次已保存')"):
                screen("visual-failed")
                raise AssertionError((key, c.eval("q('.vq-message').innerText")))
            result = _verify(current, key, model, selected)
            assert c.eval("qa('[data-vq-item]').length") == len(result["items"])
            (output / "visual-quality.json").write_text(json.dumps(current, ensure_ascii=False, indent=2))
            if assisted:
                click(".vr-compare summary")
                assert c.eval("q('.vr-compare').open && q('.vr-compare').innerText.includes('仅四帧')")
            screen(("assisted-" if assisted else "visual-") + key)
    click("[data-vq-back]")
    wait("visible(q('[data-vq-open]'))", "抽检后回到报告")
    assert "5 / " in c.eval("q('.vq-bar').innerText")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    screen("visual-summary")

    before = f"/api/compositions/{cid}/quality"
    old = bc.api(before, token, "POST", timeout=150)
    assert old["sha256"] == first["sha256"] and not old["report"]["errors"]
    for key in (_REFERENCE_GROUPS if visual_references else ("6-10", "6-7", "7-8")):
        for assisted in ([False, True] if visual_references else [False]):
            selected = []
            if assisted:
                options = bc.api(before+"/visual/references/"+key, token)
                selected = [ref["key"] for ref in options["images"]]
                assert len(selected) == (2 if key == "6-6" else 1)
            old = bc.api(before+"/visual", token, "POST", {
                "token": old["report"]["token"], "key": key, "model_key": model["key"], "reference_keys": selected,
            }, timeout=165)
            result = _verify(old, key, model, selected)
            if assisted:
                later, = [g for g in current["report"]["visual"]["groups"] if g["key"] == key]
                assert result["references"] == later["references"] and result["times_ms"] == later["times_ms"]
            (output / "visual-before.json").write_text(json.dumps(old, ensure_ascii=False, indent=2))
    assert bc.api(uri+"/quality", token) == current
