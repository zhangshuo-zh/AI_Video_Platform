"""《雨夜旧码头》局部质检。同一目标、图片、采样位置，整幅和局部各运行一次。"""
import json

import production_browser_check as bc

from journey_region_report import region_pairs

FULL = [0, 0, 1000, 1000]


def drag_box(browser, index, box):
    rect = browser.eval(f"""(()=>{{const img=qa('.vi-stage img')[{index}];
        img.scrollIntoView({{block:'center',behavior:'instant'}});
        const r=img.getBoundingClientRect();return [r.x,r.y,r.width,r.height]}})()""")
    x, y, w, h = rect
    for kind, (u, v) in (("mousePressed", box[:2]), ("mouseMoved", box[2:]), ("mouseReleased", box[2:])):
        browser.cmd("Input.dispatchMouseEvent", type=kind, x=x+w*u/1000, y=y+h*v/1000,
                    button="left", buttons=0 if kind == "mouseReleased" else 1, clickCount=1)


def _pick(c, wait, fill, key, aid, selected):
    fill("[data-vq-select]", key, "change")
    wait("qa('.vq-strip img').length===4 && !!q('[data-vr-key]')", "四帧和当前候选", 20)
    fill("[data-vi-mode]", str(aid), "change")
    wait("visible(q('.vi-stage')) && !q('[data-vq-run]').disabled", "选框就绪")
    chosen = c.eval("""(()=>{const choices=qa('.vr-card:not([hidden]) input');
      if(choices.length!==1)return '';choices[0].click();return choices[0].dataset.vrKey})()""")
    assert chosen == selected and not c.eval("visible(q('[data-vq-batch]'))")


def _check(current, model, region, key, ref):
    vis = current["report"]["visual"]
    result, = [g for g in vis["regions"] if g["key"] == key and g["region"]["asset_id"] == region["asset_id"]]
    assert not vis["groups"] and result["model_key"] == model["key"]
    assert [i["key"] for i in result["references"]] == [ref["key"]]
    assert result["region"] == region, (result["region"], region)
    assert all(i["frame"] in (2, 3) for i in result["items"].values())
    return result


def check_regions(c, token, output, uri, cid, first, model, wait, click, fill, screen, scope):
    pairs = region_pairs(scope)
    before = f"/api/compositions/{cid}"
    old = bc.api(before+"/quality", token, "POST", timeout=150)
    assert old["sha256"] == first["sha256"] and not old["report"]["errors"]
    comparisons = []
    for i, pair in enumerate(pairs):
        key, kind = pair["key"], pair["kind"]
        choices = bc.api(uri+"/quality/visual/references/"+key, token)
        ref, = [r for r in choices["images"] if r["kind"] == kind]
        aid = ref["asset_id"]
        _pick(c, wait, fill, key, aid, ref["key"])
        # 交替顺序，最后仍将实际提交参数和时间点一起留存，不以页面残留值作为结果。
        for mode in (("full", "crop") if i % 2 == 0 else ("crop", "full")):
            region = dict(asset_id=aid, left=dict(frame=2, box=pair["left"] if mode=="crop" else FULL),
                          right=dict(frame=3, box=pair["right"] if mode=="crop" else FULL))
            if mode == "full":
                c.eval("qa('[data-vi-full]').forEach(b=>b.click())")
            else:
                for idx, side in enumerate(("left", "right")):
                    drag_box(c, idx, pair[side])
                if key in ("6-10", "6-7", "10-10"):
                    c.eval("q('.vi-panel').scrollIntoView({block:'center',behavior:'instant'})")
                    screen("region-"+key)
            click("[data-vq-run]")
            wait("visible(q('[data-vq-run]'))", "局部检查完成", 165)
            assert c.eval("q('.vq-message').innerText.includes('本次已保存')"), c.eval("q('.vq-message').innerText")
            current = bc.api(uri+"/quality", token)
            result = _check(current, model, region, key, ref)
            assert c.eval("qa('.vi-history').length") == sum(
                g["key"] == key for g in current["report"]["visual"]["regions"])
            if mode == "crop" and key in ("6-10", "6-7", "10-10"):
                c.eval("q('.vi-history').scrollIntoView({block:'center',behavior:'instant'})")
                screen("region-result-"+key)
            comparisons.append(dict(version=2, mode=mode, result=result))
            print("局部对照", 2, key, kind, mode, result["elapsed_ms"], result["items"], flush=True)
            (output/"region-pairs.json").write_text(json.dumps(comparisons, ensure_ascii=False, indent=2))
    click("[data-vq-back]")
    wait("visible(q('[data-vq-open]'))", "复查后返回")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    assert len(current["report"]["visual"]["regions"]) == len(pairs)
    (output/"regions-after.json").write_text(json.dumps(current, ensure_ascii=False, indent=2))
    # 旧版严格复用同一组帧号和矩形，同一权重与参考摘要。回读新版验证结果隔离。
    for saved in list(comparisons):
        later = saved["result"]
        key, region = later["key"], later["region"]
        choices = bc.api(before+"/quality/visual/references/"+key, token)
        ref, = [r for r in choices["images"] if r["key"] == later["references"][0]["key"]]
        old = bc.api(before+"/quality/visual", token, "POST", dict(
            token=old["report"]["token"], key=key, model_key=model["key"],
            reference_keys=[ref["key"]], region=region), timeout=165)
        result = _check(old, model, region, key, ref)
        assert result["times_ms"] == later["times_ms"] and result["references"] == later["references"]
        comparisons.append(dict(version=1, mode=saved["mode"], result=result))
        print("局部对照", 1, key, result["subject"]["kind"], saved["mode"], result["elapsed_ms"], result["items"], flush=True)
        (output/"region-pairs.json").write_text(json.dumps(comparisons, ensure_ascii=False, indent=2))
    (output/"regions-before.json").write_text(json.dumps(old, ensure_ascii=False, indent=2))
    assert bc.api(uri+"/quality", token) == current
