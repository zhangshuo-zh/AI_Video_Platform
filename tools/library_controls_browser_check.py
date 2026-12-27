"""隔离 Chromium 复核创作区控件的实际边框。日间原生与夜间增强选择器分别渲染。"""

import argparse
import json
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

# 1280×800 保留常规间距，验证“新建镜头”不会单独换行。
SAMPLES = [(1440, 900), (390, 844), (820, 1180), (1280, 800), (320, 740), (2560, 1440)]
MUTATIONS = {
    "episode": (
        ".lib-shots .wr-episode-tools :is(.fv-pick,#ep-status) { min-width: 78px }",
        "",
        "分镜状态间距",
    ),
    "status": (
        ".lib-docs .doc-status-roller { height: var(--ui-hit) }",
        ".lib-docs .doc-status-roller { height: 26px }",
        "文稿操作",
    ),
    "table": (
        ".lib-shots .shot-list-panel [data-shot-list=table] thead .shot-select { padding-inline: 12px }",
        "",
        "全选列",
    ),
}

# 量取用户实际看到的选择器边框。增强按钮可能超出其外框。
RECTS = """selectors => selectors.map(s=>{
    const el=q(s);
    const ctrl=el?.closest('.fv-pick')?.querySelector('.fv-pick-btn') || el;
    if (!ctrl?.getClientRects().length) return null;
    const {x,y,width,height}=ctrl.getBoundingClientRect();
    return [x,y,width,height];
})"""


def measure(c, rows, name, *selectors):
    boxes = c.eval("(" + RECTS + ")(" + json.dumps(selectors) + ")")
    rows[name] = boxes
    assert all(box and min(box[2:]) > 0 for box in boxes), (name, selectors, boxes)
    return boxes


def equal_height(c, rows, name, *selectors):
    boxes = measure(c, rows, name, *selectors)
    heights = [b[3] for b in boxes]
    assert max(heights) - min(heights) <= 1, (name, boxes)
    return boxes


def shots(c, rows, w, theme):
    lib.route(c, "writing", 2)
    lib.wait(c, "qa('td .shot-pick').length===6")
    if w <= 920:
        lib.tap(c, "[aria-controls=shot-extra-tools]")
    lib.wait(c, "visible(q('#ep-rename'))")
    enhanced = c.eval("!!q('#ep-status').closest('.fv-pick')")
    assert enhanced == (theme == "night"), (theme, enhanced)
    status, create = measure(c, rows, "分镜状态间距", "#ep-status", "#shot-new")
    if w >= 1280:
        gap = create[0] - status[0] - status[2]
        assert gap >= 6 and abs(status[1] - create[1]) <= 1, (
            "分镜状态间距",
            status,
            create,
        )
        edges = c.eval("""(()=>{
          const header=q('[data-shot-list=table] th:last-child');
          const end=el=>el.getBoundingClientRect().right - parseFloat(getComputedStyle(el).paddingRight);
          return qa('td.shot-commands').map(td=>
            [getComputedStyle(td).textAlign, end(header)-td.querySelector('[data-shot-more]').getBoundingClientRect().right]);
        })()""")
        rows["操作列"] = edges
        aligned = all(side == "right" and abs(gap) <= 1 for side, gap in edges)
        assert len(edges) == 6 and aligned, ("操作列", edges)
    equal_height(
        c,
        rows,
        "分镜操作",
        ".sb-view-toggle",
        "#shot-batch-media",
        "#ep-rename",
        "#ep-status",
        "#shot-new",
    )
    picks = measure(
        c,
        rows,
        "全选列",
        "#shot-pick-all",
        *(f"tbody tr:nth-child({n}) .shot-pick" for n in range(1, 7)),
    )
    assert all(abs(b[0] - picks[0][0]) <= 1 for b in picks), ("全选列", picks)
    if w <= 920:
        equal_height(
            c,
            rows,
            "分镜定位",
            ".cs-address",
            ".cs-seek [data-cs-step]",
            "[aria-controls=shot-episodes]",
        )
        lib.tap(c, "[aria-controls=shot-episodes]")
    equal_height(c, rows, "分集新建", "#ep-title", "#ep-create")


def check(c, rows, w, h, theme):
    lib.size(c, w, h, theme)
    shots(c, rows, w, theme)
    lib.route(c, "writing", 0)
    equal_height(
        c,
        rows,
        "文稿操作",
        "#doc-status",
        "#doc-ai",
        "#doc-extract",
        "#doc-save",
        "#doc-hist",
    )
    if w >= 1280:
        for mode in ("展开", "折叠"):
            label = "文稿目录" + mode
            handle, body = measure(c, rows, label, "#doc-tree-toggle", "#doc-text")
            assert (
                body[0] <= handle[0] and handle[0] + handle[2] <= body[0] + body[2]
                and handle[1] >= 0 and handle[1] + handle[3] <= body[1]
                and c.eval("q('#doc-tree-toggle').closest('.card-head').contains(q('#doc-editor-title'))")
            ), (
                "文稿目录" + mode,
                handle,
                body,
            )
            c.eval("q('#doc-tree-toggle').click()")
            lib.wait(
                c,
                "q('#doc-split').classList.contains('is-tree-collapsed')==="
                + ("true" if mode == "展开" else "false"),
            )
    lib.route(c, "assets", 0)
    equal_height(
        c,
        rows,
        "资产筛选",
        ".asset-view-toggle",
        "#cut-compare",
        "#asset-search",
        "#asset-preparation",
    )
    if w >= 1280:
        (sort,) = measure(c, rows, "资产排序", "#asset-sort")
        assert sort[2] >= 108, ("资产排序", sort)
        if theme == "night":
            assert c.eval(
                "q('#asset-sort').closest('.fv-pick').scrollWidth<=q('#asset-sort').closest('.fv-pick').clientWidth"
            )
        c.eval("q('[data-view-mode=grid]').click()")
        lib.wait(c, "qa('.asset-grid .asset-card').length===3")
        card = ".asset-grid .asset-card"
        for label, child in (("资产卡片", ""), ("卡片底部操作", " [data-studio]")):
            selectors = [f"{card}:nth-child({n}){child}" for n in range(1, 4)]
            cards = equal_height(c, rows, label, *selectors)
            assert all(abs(card[1] - cards[0][1]) <= 1 for card in cards), (
                label,
                cards,
            )
    lib.route(c, "assets", 1)
    equal_height(
        c,
        rows,
        "资产目标",
        ".as-target-card [data-kind]",
        "#as-target",
        "#as-draft-name",
    )
    if w >= 1180:
        fields = ("#as-f-growth_arc", "#as-text-prompt")
        a, b = equal_height(c, rows, "人物文本域", *fields)
        assert abs(a[1] - b[1]) <= 1 and abs(a[2] - b[2]) <= 1, ("人物文本域", a, b)
    lib.route(c, "knowledge", 0)
    equal_height(c, rows, "画风词缀", "#kn-affix-name", "#kn-affix-cat")
    lib.route(c, "knowledge", 2)
    left, right = equal_height(
        c,
        rows,
        "设定和图库搜索",
        "[data-st-search]",
        ".st-images [data-lib-filters] input",
    )
    (grid,) = measure(c, rows, "图库宽度", ".st-images .lib-grid")
    assert abs(right[2] - grid[2]) <= 1, ("图库宽度", right, grid)
    if w > 1100:
        assert abs(left[1] - right[1]) <= 1, ("图库搜索顶边", left, right)
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def run(frontend):
    with bc.isolated_browser(lib.RECORD, frontend=frontend) as (c, token), closing(c.s):
        lib.sample(token, None)
        bc.mc.go(c, bc.BASE + "/#assets")
        lib.wait(c, "qa('.asset-row,.asset-card').length>=3")
        for theme in ("night", "day"):
            for w, h in SAMPLES:
                rows = {}
                try:
                    check(c, rows, w, h, theme)
                finally:
                    print(theme, w, h, json.dumps(rows, ensure_ascii=False), flush=True)
        assert "/api/jobs" not in c.eval("window.calls")
    print("通过 · 双主题创作区控件", len(SAMPLES) * 2, "组")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--frontend", type=Path)
    choice.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not args.mutation:
        return run(args.frontend or bc.mc.H.FRONTEND)
    original, change, label = MUTATIONS[args.mutation]
    with bc.mutated_frontend("css/library-ux.css", original, change) as frontend:
        try:
            run(frontend)
        except AssertionError as exc:
            assert exc.args[0][0] == label, exc
            print("已拦截变异", exc)
        else:
            raise AssertionError("未拦截变异 " + label)


if __name__ == "__main__":
    main()
