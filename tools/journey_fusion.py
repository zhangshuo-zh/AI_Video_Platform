"""真实产线中核对按需检查、无重复推理和两个版本的隔离。"""
import json

import production_browser_check as bc
from journey_region_report import region_pairs
from journey_regions import FULL, _check, _pick, drag_box


def _requested(pair, aid):
    return {"asset_id": aid, **{side: dict(frame=n, box=pair[side])
                               for n, side in enumerate(("left", "right"), 2)}}


def _record(folder, version, data, pair, ref, model, requested):
    key = pair["key"]
    visual = data["report"]["visual"]
    sample, = [g for g in visual["regions"] if g["key"] == key]
    decision, = [d for d in visual["fusion"] if d["key"] == key]
    full = _requested(dict(left=FULL, right=FULL), ref["asset_id"])
    other = sample.get("other_view")
    _check(data, model, requested if other else full, key, ref)
    base = other or sample
    assert base["region"] == full and "other_view" not in base
    assert decision["asset_id"] == ref["asset_id"]
    assert decision["elapsed_ms"] == sample["elapsed_ms"] + (other["elapsed_ms"] if other else 0)
    print("按需核对", version, key, decision, flush=True)
    name = "before" if version == 1 else "after"
    (folder / f"fusion-{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return 2 if other else 1


def check_fusion(c, token, output, uri, cid, first, model, wait, click, fill, screen):
    before = f"/api/compositions/{cid}/quality"
    old = bc.api(before, token, "POST", timeout=150)
    assert old["sha256"] == first["sha256"] and not old["report"]["errors"]
    checks = []
    for pair in region_pairs("prop"):
        key = pair["key"]
        choices = bc.api(uri + "/quality/visual/references/" + key, token)
        ref, = [r for r in choices["images"] if r["kind"] == "prop"]
        aid = ref["asset_id"]
        region = _requested(pair, aid)
        _pick(c, wait, fill, key, aid, ref["key"])
        for i, side in enumerate(("left", "right")):
            drag_box(c, i, pair[side])
        click("[data-vf-start]")
        wait("visible(q('[data-vf-start]'))", "按需核对结束", 320)
        current = bc.api(uri + "/quality", token)
        calls = _record(output, 2, current, pair, ref, model, region)
        assert c.eval(f"q('.vq-message').innerText.includes('新增 {calls} 次推理')"), c.eval("q('.vq-message').innerText")
        assert c.eval("visible(q('[data-vf-item=prop]'))")
        c.eval("q('.vf-summary').scrollIntoView({block:'center',behavior:'instant'})")
        screen("fusion-" + key)
        # 重复操作不能再次推理或让已有复核失效。
        click("[data-vf-start]")
        wait("q('.vq-message').innerText.includes('新增 0 次推理')", "复用按需结果", 15)
        assert bc.api(uri + "/quality", token) == current
        checks.append((pair, ref, region))
    click("[data-vq-back]")
    wait("visible(q('[data-vq-open]'))", "复查后返回")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    for pair, ref, region in checks:
        args = dict(key=pair["key"], model_key=model["key"], reference_keys=[ref["key"]], region=region)
        for phase in ("start", "supplement"):
            old = bc.api(before + "/visual", token, "POST",
                         dict(args, token=old["report"]["token"], adaptive=phase), timeout=165)
            step = old.pop("adaptive")
            assert step["action"] == ("full" if phase == "start" else "crop")
            if not step["next"]:
                break
            assert phase == "start" and step["next"] == "supplement"
        _record(output, 1, old, pair, ref, model, region)
        again = bc.api(before + "/visual", token, "POST",
                       dict(args, token=old["report"]["token"], adaptive="start"), timeout=20)
        assert again.pop("adaptive")["action"] == "reuse" and again == old
    assert bc.api(uri + "/quality", token) == current
