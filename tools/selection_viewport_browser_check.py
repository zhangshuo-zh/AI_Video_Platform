"""在实际批量列表中独立改变可视区域。模拟窗口事件，不能代替系统键盘或原生弹层验收。"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import selection_touch_browser_check as tc

RECORDER = (
    tc.RECORDER
    + r"""
// 用同一个 VisualViewport 派发事件，保留页面原先的监听和布局视口。
window.applyArea = (top, height, event, scale = 1) => {
  for (const [key,value] of Object.entries({height,offsetTop:top,scale}))
    Object.defineProperty(visualViewport, key, {configurable:true, value});
  visualViewport.dispatchEvent(new Event(event));
};
window.readArea = sel => {
  const el=q(sel), bar=q('.selection-tools'), field=el.getBoundingClientRect();
  const bounds=bar.getBoundingClientRect(), toggle=q('.selection-toggle').getBoundingClientRect();
  const top=visualViewport.offsetTop, bottom=top+visualViewport.height;
  return {
    top,bottom,page:scrollY,bar:[bounds.top,bounds.bottom],field:[field.top,field.bottom],
    inside:field.top>=top && field.bottom<=bottom && !!point(sel),
    header:toggle.top>=top && toggle.bottom<=bottom && !!point('.selection-toggle'),
    fits:bounds.top>=top && bounds.bottom<=bottom+1,
    active:document.activeElement===el, value:el.value,
    row:q('input[data-pick]:checked, input[data-pick-shot]:checked').getBoundingClientRect().top,
  }
};
"""
)

MUTATIONS = [
    (
        "js/workspace/shot-selection.js",
        "style.value ||= state.style || '';",
        "style.value = '';",
        "切页后批量输入值",
    ),
    ("css/selection-touch.css", "top:var(--selection-top,52px)", "top:52px", "偏移后的输入"),
    (
        "js/ui/selection-tools.js",
        "bar.style.setProperty('--selection-space',",
        "bar.style.setProperty('--no-space',",
        "短视口边界",
    ),
    ("js/ui/selection-tools.js", "stopWatching?.();", "void 0;", "收起后停止监听"),
    ("js/ui/selection-tools.js", "if (opening || blocked)", "if (opening)", "未吸顶时输入可达"),
    ("js/ui/selection-tools.js", "space < 110", "space < 0", "横屏仍能编辑"),
    (
        "js/ui/selection-tools.js",
        "for (const box of [fields, bar])",
        "for (const box of [bar])",
        "选项返回时仍可见",
    ),
]


def area(c, top, height, event="resize"):
    c.eval(f"applyArea({top},{height},'{event}')")
    tc.settle(c)


def snapshot(c, path, name):
    if path:
        c.eval("""(()=>{
          const shade=document.createElement('div');
          shade.id='test-overlay';
          const {height,offsetTop}=visualViewport;
          shade.style.cssText='position:fixed;inset:0;z-index:2147483647;pointer-events:none;'
            +'box-shadow:inset 0 '+offsetTop+'px #8130159e,inset 0 -'+(innerHeight-offsetTop-height)+'px #8130159e';
          document.body.append(shade);
        })()""")
        tc.capture(c, path, name)
        c.eval("q('#test-overlay').remove()")


def run_case(c, w, h, review, theme, output, before, previous_style):
    tc.route(c, review)
    name = f"{theme}-{w}-" + ("review" if review else "shots")
    attr = "data-pick" if review else "data-pick-shot"
    number = c.eval(f"qa('input[{attr}]')[13].getAttribute('{attr}')")
    row = f'input[{attr}="{number}"]'
    field = "#batch-review-note" if review else "#shot-batch-style"
    tc.reveal(c, row)
    c.eval(f"window.previous=q('{row}');void 0")
    tc.tap(c, row)
    ready = (
        "!previous.isConnected" if before else "!q('[data-rq-verifying]') && !!q('#batch-review-note')"
    )
    tc.wait(c, f"q('{row}')?.checked" + (f" && {ready}" if review else ""))
    tc.settle(c)
    tc.tap(c, ".selection-toggle")
    tc.tap(c, field)
    # 同一集切换页面会恢复批量风格，取消审核勾选则应清空备注。先验证触控聚焦
    # 和上一轮的值，再全选替换，避免把本轮文字追加在已保留的风格后。
    saved = c.eval(f"readArea('{field}')")
    assert saved["inside"] and saved["active"], ("输入框触控定位", name, saved)
    expected = "" if review else previous_style
    assert saved["value"] == expected, ("切页后批量输入值", name, saved, expected)
    if expected:
        c.eval(f"q('{field}').select()")
    text = f"春雨 {w} {theme}"
    c.cmd("Input.insertText", text=text)
    initial = c.eval(f"readArea('{field}')")
    assert initial["inside"] and initial["active"] and initial["value"] == text, (name, initial)
    result = {"case": name, "saved": saved, "initial": initial}

    def point(label, top, height, event="resize"):
        area(c, top, height, event)
        info = c.eval(f"readArea('{field}')")
        assert info["active"] and info["value"] == text, (name, label, info)
        assert c.eval(f"q('{row}').checked && document.documentElement.scrollWidth<=innerWidth")
        result[label] = info
        return info

    # 高度变化和平移分别发事件。键盘可能先压缩窗口，之后视口才跟随输入。
    keyboard = min(h - 190, h // 2)
    point("resize", 0, keyboard)
    offset = point("offset", 177, keyboard, "scroll")
    if w == 390:
        snapshot(c, output, name + "-offset")
    if not before:
        assert offset["inside"] and offset["header"], ("偏移后的输入", name, offset)
    short = point("short", 177, 144)
    if not before:
        assert short["fits"] and short["inside"] and short["header"], ("短视口边界", name, short)
    # 横屏键盘与浏览器工具栏同时出现时，允许批量栏内部滚动。
    if w == 844:
        tiny = point("tiny", 0, 125)
        snapshot(c, output, name + "-tiny")
        if not before:
            assert tiny["inside"] and tiny["fits"], ("横屏仍能编辑", name, tiny)
            assert c.eval(
                "q('.selection-fields').scrollHeight<=q('.selection-fields').clientHeight"
            ), "横屏单层滚动"
    restored = point("restored", 0, h)
    assert restored["inside"] and restored["header"], (name, restored)
    assert abs(restored["page"] - initial["page"]) <= 2, ("收键盘后页面跳动", name, result)
    assert abs(restored["row"] - initial["row"]) <= 2, ("收键盘后勾选行跳动", name, result)
    # 用户主动滚动时，视口事件不能将页面吸回初始位置。
    c.eval("window.scrollBy(0,-36)")
    tc.settle(c)
    manual = c.eval("scrollY")
    assert restored["page"] - manual >= 35
    position = point("toolbar", 0, h - 42, "scroll")
    assert abs(position["page"] - manual) <= 1, ("保留手动滚动", name)
    area(c, 0, h)
    if not review and theme == "day":
        # 由浏览器按首字检索原生控件。避免把桌面 End 键当作移动端菜单确认。
        sel = "#shot-batch-asset"
        c.eval(f"q('{sel}').focus({{preventScroll:true}})")
        c.cmd("Input.dispatchKeyEvent", type="char", key="角", text="角")
        tc.settle(c)
        area(c, 140, 134)
        picker = c.eval(f"readArea('{sel}')")
        result["picker"] = picker
        assert picker["active"] and picker["value"] == "1", (name, picker)
        if not before:
            assert picker["inside"], ("选项返回时仍可见", name, picker)
        area(c, 0, h)
        assert c.eval(f"q('{sel}').value==='1' && q('{field}').value==={json.dumps(text)}")
    tc.tap(c, ".selection-toggle")
    previous = c.eval("q('.selection-tools').style.cssText")
    area(c, 160, 162)
    if not before:
        assert previous == c.eval("q('.selection-tools').style.cssText"), "收起后停止监听"
    area(c, 0, h)
    tc.tap(c, ".selection-jump")
    assert c.eval(f"document.activeElement===q('{row}') && !!point('{row}')"), name
    if w == 390:
        # 回到列表开头，让工具栏停在自然位置。输入时键盘升起可能把整栏挡住。
        c.eval("window.scrollTo(0,0)")
        tc.settle(c)
        c.eval("window.scrollBy(0,q('.selection-tools').getBoundingClientRect().top - 200)")
        tc.settle(c)
        tc.tap(c, ".selection-toggle")
        tc.tap(c, field)
        assert c.eval(f"readArea('{field}').field[0]>180"), (
            "自然位置前置条件",
            c.eval(f"readArea('{field}')"),
        )
        before_y = c.eval("scrollY")
        low = point("low", 0, 180)
        if not before:
            assert low["inside"] and low["fits"], ("未吸顶时输入可达", name, low)
            assert 0 < low["page"] - before_y <= 230
        point("wide-again", 0, h)
        tc.tap(c, ".selection-toggle")
    tc.tap(c, "[data-batch=clear]" if review else "#shot-batch-clear")
    tc.wait(c, "!q('[data-batch]')" if review else "q('#shot-batch-bar').hidden")
    assert not c.eval("window.__errs")
    print(name, "偏移后", offset["field"], "短窗口", short["bar"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=tc.FRONTEND)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--theme", choices=["day", "night"], default="day")
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if not __debug__ or (args.before and args.mutations):
        parser.error("必须开启断言，变异不能在基线模式运行")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    if args.mutations:
        for path, original, altered, label in MUTATIONS:
            with tempfile.TemporaryDirectory(prefix="fv-selection-vv-") as tmp:
                copy = Path(tmp) / "frontend"
                shutil.copytree(args.frontend, copy)
                target = copy / path
                source = target.read_text()
                assert source.count(original) == 1, original
                target.write_text(source.replace(original, altered))
                assert altered in target.read_text()
                result = subprocess.run(
                    [sys.executable, __file__, "--frontend", str(copy)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode and label in result.stderr.splitlines()[-1], (
                    label,
                    result.stderr[-950:],
                )
                print("变异命中", label, flush=True)
    rows = []
    with tc.bc.isolated_browser(RECORDER, frontend=(args.before or args.frontend).resolve()) as (
        c,
        token,
    ):
        tc.seed(token)
        c.cmd("Page.navigate", url=tc.bc.BASE + "/#review/1")
        tc.wait(c, "window.q && q('[data-pick]')")
        c.eval(f"document.documentElement.dataset.theme='{args.theme}'")
        previous_style = ""
        for w, h in tc.VIEWS:
            tc.size(c, w, h)
            area(c, 0, h)
            for review in [True, False]:
                row = run_case(
                    c, w, h, review, args.theme, args.out, bool(args.before), previous_style
                )
                rows.append(row)
                if not review:
                    previous_style = row["initial"]["value"]
        print("通过", len(rows), c.cmd("Browser.getVersion")["product"])
    if args.out:
        (args.out / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
