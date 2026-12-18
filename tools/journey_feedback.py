"""《雨夜旧码头》隔离浏览器验收。仅向刚合成且校验一致的临时版本装入历史回执。"""
import json

import production_browser_check as bc
from journey_feedback_report import FEEDBACK, pair_index, people_evidence, read
from journey_visual import _register_refs


def check_feedback(c, token, output, inputs, cid, current_id, wait, click, screen):
    from composition import quality, visual_report
    from repositories import composition_quality as reports
    from repositories.compositions import compositions

    root = inputs/"region-quality-20261217"
    previous = inputs/"reference-quality-20261217"/"verified"
    live = inputs/"fusion-quality-20261217"/"live"
    first, last = (f"/api/compositions/{i}/quality" for i in (cid, current_id))
    _register_refs(inputs/"rain-repair-20261216"/"refs", read(output/"journey.json")["composition"]["timeline"])
    bc.api(first, token, "POST", timeout=120)
    idx = pair_index(root)
    for v, comp, stamp in ((1, cid, "before"), (2, current_id, "after")):
        row = compositions.get(comp)
        raw = read(live/f"fusion-{stamp}.json")
        assert raw["sha256"] == row["sha256"] and raw["version"] == row["version"] == v
        old = reports.latest(comp)
        data = json.loads(old["report_json"])
        assert old["snapshot"] == quality._snapshot(row) and not old["confirmed_at"] and "visual" not in data
        people = people_evidence(root, previous, v, idx)
        people["regions"].extend(raw["report"]["visual"]["regions"])
        _, plan = quality._visual_plan(row, old)
        people["total"] = len(plan)
        for sample in people["regions"]:
            group, = [g for g in plan if sample["key"] == g["key"]]
            assert all(group[k] == sample[k] for k in ("shots", "times_ms", "kind"))
            assert sample["subject"]["id"] in [t["id"] for t in group["targets"]]
        assert reports.save(row, bc.mc._admin_id(), old["snapshot"], visual_report.combine(data, people), old)
    initial = bc.api(last, token)["report"]
    assert initial["visual"]["review"]["pending"] == 4
    for key, code in FEEDBACK:
        report = bc.api(first, token)["report"]
        pair, = [s for s in report["visual"]["regions"] if s["key"] == key and s["subject"]["kind"] == "character"]
        aid = pair["subject"]["id"]
        bc.api(first+"/visual/feedback", token, "POST", dict(key=key, asset_id=aid, code=code, verdict="angle",
                                                            calibrate=True, token=report["token"]))
    new = bc.api(last, token)["report"]
    assert new["token"] == initial["token"] and new["findings"] == initial["findings"]
    assert new["visual"]["review"]["pending"] == new["visual"]["review"]["spot"] == 2
    click("[data-dq-close]")
    click("[data-quality-open]")
    click("[data-vq-open]")
    wait("visible(q('[data-vb-next=spot]'))", "下一版可抽看")
    visited = set()
    for _ in range(2):
        click("[data-vb-next=spot]")
        wait("qa('.vq-strip img').length===4 && !!q('[data-vb-status=spot]')", "四帧与抽看证据", 20)
        key = c.eval("q('[data-vq-select]').value")
        code = c.eval("q('[data-vb-status=spot]').closest('[data-vf-item]').dataset.vfItem")
        assert c.eval("q('[data-vb-status=spot]').innerText.includes('沿用 v1')")
        visited.add((key, code))
        c.eval("q('.vf-summary').scrollIntoView({block:'center',behavior:'instant'})")
        screen("feedback-"+key)
    assert visited == {("6-7", "outfit"), ("7-8", "face")}
    click("[data-vb-next=pending]")
    wait("q('[data-vq-select]').value==='6-7' && qa('.vq-strip img').length===4", "两帧都报疑点仍需核实")
    face = f'[data-vi-id="{aid}"] [data-vf-item=face]'
    assert c.eval(f"!!q('{face} [data-vb-status=pending]') && !q('{face} [data-vb-learn]')")
    click(face+" summary")
    click(face+" [data-vb-verdict=angle]")
    wait(f"!!q('{face} [data-vb-status=reviewed]')", "单项人工确认")
    assert bc.api(last, token)["report"]["visual"]["review"]["spot"] == 2
    click(face+" summary")
    click(face+" [data-vb-verdict=undo]")
    wait(f"!!q('{face} [data-vb-status=pending]')", "撤回恢复")
    assert bc.api(last, token)["report"]["visual"] == new["visual"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 首版反馈、次版两项抽看、人工确认与撤销，原始回执保持一致")


def check_samples(c, token, output, inputs, sample_dir, cid, current_id, wait, click, screen):
    """将可比回执装入隔离库，用真实项目 API 保存人工标签并逐项核对七种策略。"""
    from composition import quality, visual_evaluation as ev, visual_report
    from repositories import composition_quality as reports
    from repositories.compositions import compositions
    from journey_evaluation_report import evaluate, historical, versions

    expected = ev.compare(evaluate(historical(inputs, sample_dir)), True)
    project = None
    for v, _, visual, _, labels in versions(inputs, sample_dir):
        comp = cid if v == 1 else current_id
        path = f"/api/compositions/{comp}/quality"
        row = compositions.get(comp)
        project = row["project_id"]
        old = reports.latest(comp)
        data = json.loads(old["report_json"])
        assert old["snapshot"] == quality._snapshot(row) and not old["confirmed_at"]
        visible = dict(visual, total=data["visual"]["total"], feedback=data["visual"].get("feedback", []))
        merged = visual_report.combine(data, visible)
        assert reports.save(row, bc.mc._admin_id(), old["snapshot"], merged, old)
        original = bc.api(path, token)
        for example in labels:
            if example["version"] != v:
                continue
            key, code, truth = example["key"], example["code"], example["manual"]
            target, = [r["subject"] for r in visible["regions"] if r["key"] == key and code in r["items"]]
            body = dict(key=key, asset_id=target["id"], code=code, token=original["report"]["token"],
                        category="occlusion" if truth == "unclear" else "general", truth=truth)
            assert bc.api(path+"/visual/samples", token, "POST", body)["code"] == code
        assert bc.api(path, token) == original
    actual = bc.api(f"/api/projects/{project}/quality/samples?common=true", token)
    assert actual["count"] == 22 and actual["common_count"] == expected["common_count"] == 20
    assert actual["strategies"] == expected["strategies"]
    (output/"library.json").write_text(json.dumps(actual, ensure_ascii=False, indent=2))
    click("[data-vq-back]")
    wait("visible(q('[data-vq-open]'))", "重读报告")
    click("[data-vs-open]")
    wait("qa('[data-vs-row]').length===22", "项目样本")
    click(".vs-fields [name=common]")
    wait("qa('[data-vs-row]').length===20 && !q('[data-vs-export]').disabled", "全视角对照")
    assert c.eval("qa('[data-vs-mode]').length===7 && q('[data-vs-mode=calibrated] td:nth-child(6)').innerText==='2'")
    screen("library")
    click(".vs-fields [name=common]")
    wait("qa('[data-vs-row]').length===22", "显示全部已保存回执")
    c.eval("q('.vs-fields [name=code]').value='prop';q('.vs-fields [name=code]').dispatchEvent(new Event('change',{bubbles:true}))")
    wait("qa('[data-vs-row]').length===6", "仅道具")
    assert c.eval("q('[data-vs-mode=economy]').innerText.includes('3/3') && !window.__errs.length")
    screen("props")
    print("通过 · 两版 22 项样本、7 种策略、6 项道具及按真实回执去重的耗时")
