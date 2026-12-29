"""临时库与 Chrome 检查同一操作在页面、弹窗、模式切换和批量选择中的实际配色。"""

import argparse
import colorsys
import json
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
import typography_browser_check as typography
from platform_ui_browser_check import key, wait

# 只给本次标签页加规则，必须命中指定控件及指定失败原因。
MUTATIONS = {
    "gradient": ("#btn-new-project", "background-image:linear-gradient(red,blue)", "纯色"),
    "selection": ("[data-view-mode][aria-pressed=true]", "background:var(--accent)", "底色"),
    "danger": ("#del-ok:enabled", "background:var(--field)", "底色"),
    "disabled": ("#asset-batch-delete-btn:disabled", "color:var(--bad)", "文字"),
    "contrast": ("#np-cancel", "-webkit-text-fill-color:var(--panel)", "对比度"),
    "focus": ("#np-create", "outline:none", "焦点"),
}

PROBE = (
    typography.PROBE
    + r"""
window.settle = async () => {
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  await Promise.allSettled(document.getAnimations().filter(a=>{
    const t=a.effect?.getTiming();return t?.iterations===1 && t.duration<500;
  }).map(a=>a.finished));
};
window.palette = () => {
  const swatch=document.createElement('i'), colors={};
  document.body.append(swatch);
  for(const k of ['accent','accent-fg','panel','field','line','line-strong','take-border','ink','ink-2',
      'selected-bg','selected-ink','selected-line','warn','warn-soft','ok','ok-soft',
      'bad','bad-soft','danger-fg','disabled-bg','disabled-ink','disabled-line']){
    if(!getComputedStyle(document.documentElement).getPropertyValue('--'+k))throw Error('缺少 --'+k);
    swatch.style.color='var(--'+k+')';colors[k]=getComputedStyle(swatch).color;
  }
  swatch.remove();
  return colors;
};
window.readPaint = (selector,text) => qa(selector)
  .filter(e=>!text || e.innerText.trim()===text)
  .map(e=>{
    const s=getComputedStyle(e),mark=getComputedStyle(e,'::after');
    return {shown:e.checkVisibility({visibilityProperty:true,opacityProperty:true}),
      text:e.innerText, bg:s.backgroundColor, ink:s.color, fill:s.webkitTextFillColor, line:s.borderTopColor,
      border:s.borderTopStyle==='solid' && parseFloat(s.borderTopWidth)===1,
      underline:s.boxShadow===s.color+' 0px -2px 0px 0px inset',
      marker:mark.content!=='none' && parseFloat(mark.height)>0 && parseFloat(mark.width)>=2 && mark.backgroundColor===s.color,
      solid:s.backgroundImage==='none' && s.backgroundColor.startsWith('rgb(') && s.filter==='none',
      disabled:e.disabled===true, cursor:s.cursor, ratio:s.backgroundImage==='none'?paintRatio(e):null,
      focus:e.matches(':focus-visible') && s.outlineStyle==='solid' && parseFloat(s.outlineWidth)>=2
        && s.outlineColor!=='rgba(0, 0, 0, 0)' && s.outlineColor!==s.backgroundColor};
  });
"""
)

# 比较实际控件和主题变量，并独立检查颜色方向，防止整组变量同步改错。
ROLES = {
    "主操作": ("accent", "accent-fg"),
    "次操作": ("panel field", "ink ink-2", "line line-strong take-border"),
    "选中": ("selected-bg", "selected-ink", "selected-line"),
    "当前页": ("selected-bg", "selected-ink"),
    "待处理": ("warn-soft", "warn"),
    "已完成": ("ok-soft", "ok"),
    "危险": ("bad-soft", "bad"),
    "确认删除": ("bad", "danger-fg"),
    "禁用": ("disabled-bg", "disabled-ink", "disabled-line"),
}


def check_palette(colors):
    def rgb(name):
        value = colors[name]
        assert value.startswith("rgb("), (name, value)
        return tuple(map(int, value[4:-1].split(",")))

    for name in ("accent", "warn", "warn-soft"):
        r, g, b = rgb(name)
        assert r > g > b and r - b >= 20, (name, colors[name])
    for name in ("selected-ink", "selected-bg", "ok", "ok-soft"):
        r, g, b = rgb(name)
        assert g > b > r, (name, colors[name])
    r, g, b = rgb("bad")
    assert r > max(g, b) + 25, colors["bad"]
    for name in ("disabled-bg", "disabled-ink"):
        assert colorsys.rgb_to_hls(*(v / 255 for v in rgb(name)))[2] <= 0.2, (name, colors[name])


def check(c, item, width, theme, screens):
    js = c.eval
    js(f"document.documentElement.dataset.theme='{theme}'")
    colors = js("palette()")
    check_palette(colors)
    ratios = []

    def visit(page, sub=0):
        assert js(f"visitType('{page}',{{sub:{sub}}})") == page
        assert js("document.documentElement.scrollWidth<=innerWidth+1"), page
        js("settle()")

    def described(selector, expected):
        links = js(f"""q('{selector}').getAttribute('aria-describedby')?.split(/\\s+/).map(id=>{{
          const note=document.getElementById(id);
          return [id,note?.checkVisibility({{visibilityProperty:true,opacityProperty:true}})?note.innerText:''];
        }})""")
        assert links and set(dict(links)) == set(expected), (selector, links)
        for name, phrase in expected.items():
            assert phrase in dict(links)[name], (selector, phrase, links)

    def inspect(selector, role, text=None, *, focused=False):
        rows = js(f"readPaint('{selector}',{json.dumps(text)})")
        assert rows, (selector, role, text)
        for row in rows:

            def expect(ok, label):
                if not ok:
                    raise AssertionError((selector, label, role, theme, width, row))

            expect(row["shown"], "显示")
            expect(row["solid"], "纯色")
            expect(row["disabled"] == (role == "禁用"), "禁用状态")
            if role == "禁用":
                expect(row["cursor"] == "not-allowed", "禁用光标")
            if role == "当前页":
                expect(row["marker"], "当前页标记")
            if focused:
                expect(row["focus"], "焦点")
            # 紧凑标签可用 2px 内底线。它必须使用实际选中文字色。
            bg, ink, *line = ROLES[role]
            expect(row["bg"] in [colors[k] for k in bg.split()], "底色")
            expect(row["ink"] in [colors[k] for k in ink.split()], "文字")
            if role == "选中" and row["underline"]:
                expect(row["ink"] == colors["selected-line"], "底线")
            elif line:
                expect(row["border"] and row["line"] != row["bg"], "细描边")
                expect(row["line"] in [colors[k] for k in line[0].split()], "边线")
            expect(row["ratio"] >= 4.5, "对比度")
            expect(row["fill"] == row["ink"], "实际字色")
            if role == "确认删除":
                print(theme, width, "永久删除对比度", round(row["ratio"], 2))
            ratios.append(row["ratio"])

    visit("production")
    if width > 860:
        inspect("#nav .nav-item[aria-current]", "当前页")
    for label in ("待处理", "需要处理", "已完成"):
        inspect(".view.on .chip", "已完成" if label == "已完成" else "待处理", label)
    visit("projects")
    inspect("#btn-new-project", "主操作")
    js("q('#btn-new-project').click()")
    wait(c, "document.activeElement===q('#np-name')", "弹窗初始焦点")
    js("settle()")
    inspect("#np-cancel", "次操作")
    js("q('#np-cancel').focus()")
    key(c, "Tab")
    inspect("#np-create", "主操作", focused=True)
    bc.capture(c, screens, f"{theme}-{width}-dialog", 0)
    key(c, "Escape")
    wait(c, "q('#new-modal').hidden && document.activeElement===q('#btn-new-project')", "关闭回焦")

    # 同一菜单既有隐藏模板，也有弹出的可操作副本。只操作后者，核完配色即取消。
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=2, y=2)
    js("q('[data-more]').click()")
    wait(c, "qa('[data-act=delete]').some(visible)", "项目菜单")
    js("qa('[data-act=delete]').find(visible).click()")
    wait(c, "!!q('#del-summary b')", "删除清点")
    js("settle()")
    inspect("#del-ok", "禁用")
    described("#del-ok", {"del-summary": "将删除", "del-confirm-label": "输入项目名"})
    js("""q('#del-confirm').value=q('#del-summary b').innerText;
          q('#del-confirm').dispatchEvent(new Event('input'));settle()""")
    inspect("#del-ok:enabled", "确认删除")
    js("q('#del-cancel').click()")
    assert js("q('#del-modal').hidden && !!q('[data-more]')")

    visit("assets")
    inspect(".sub-chip[aria-current]", "选中")
    inspect("#btn-new-asset", "主操作")
    inspect("#btn-character-qa", "次操作")
    inspect(".asset-stats [data-quick-complete]", "待处理")
    inspect("[data-kind][aria-pressed=true]", "选中")
    mode = "[data-view-mode][aria-pressed=true]"
    inspect(mode, "选中")
    before = js(f"q('{mode}').dataset.viewMode")
    js("q('[data-view-mode][aria-pressed=false]').click();settle()")
    assert js(f"qa('{mode}').length===1 && q('{mode}').dataset.viewMode!=='{before}'")
    inspect(mode, "选中")
    js("q('#asset-batch-toggle').click();settle()")
    inspect("#asset-batch-toggle[aria-pressed=true]", "选中")
    for selector in ("#asset-pair", "#asset-checklist", "#asset-batch-delete-btn:disabled"):
        inspect(selector, "禁用")
    assert js("q('#asset-pair').innerText.includes('选两项有图资产')"), "禁用原因"
    described("#asset-checklist", {"asset-batch-selected-count": "请先勾选资产"})
    described(
        "#asset-batch-delete-btn",
        {"asset-batch-selected-count": "请先勾选资产", "asset-delete-rules": "受保护项会自动跳过"},
    )
    js("q('#asset-batch-select-shown').click();settle()")
    inspect("#asset-checklist", "主操作")
    assert js("q('#asset-batch-selected-count').innerText.trim()==='已选 1 项'"), "选择后提示更新"
    inspect("#asset-batch-delete-btn", "危险")
    inspect("#asset-pair", "禁用")
    for view, selected in (("grid", ".asset-card"), ("list", ".asset-row")):
        js(f"q('[data-view-mode={view}]').click();settle()")
        picked = selected + ".is-selected:has([data-select-asset]:checked)"
        assert js(f"qa('{picked}').length===1"), "切换模式保留所选"
        row = js(f"""(()=>{{
          const card=q('{picked}'), s=getComputedStyle(card), title=card.querySelector('.asset-title');
          const tick=card.querySelector('[data-select-asset]:checked');
          return [s.backgroundColor,s.boxShadow,visible(tick) && getComputedStyle(tick).accentColor,
                  visible(title),paintRatio(title)];
        }})()""")
        bg, edge, tick, shown, ratio = row
        assert (
            bg == colors["selected-bg"]
            and tick == colors["selected-ink"]
            and edge == colors["selected-line"] + " 3px 0px 0px 0px inset"
        ), (view, row)
        assert shown and ratio >= 4.5, (view, row)
        ratios.append(ratio)
        bc.capture(c, screens, f"{theme}-{width}-batch-{view}", 0)
    js("q('#asset-batch-toggle').click()")

    visit("assets", 2)
    wait(c, "q('.xc-desk')?.getAttribute('aria-busy')==='false'", "校对读取结束")
    inspect(f"#as-item-{item}.is-decided .as-item-head .chip", "已完成", "已入库")
    visit("generate")
    js("q('#gen-batch-toggle').click();settle()")
    inspect("#gen-batch-toggle[aria-pressed=true]", "选中")
    inspect("#gen-batch-retry-btn", "禁用")
    described(
        "#gen-batch-retry-btn",
        {"gen-batch-selected-count": "已选 0 项", "gen-batch-rules": "本地失败作业"},
    )
    js("q('#gen-batch-toggle').click()")
    assert js("document.documentElement.dataset.theme") == theme
    assert not js("window.__errs"), js("window.__errs")
    print(theme, width, len(ratios), "处文字最低对比度", round(min(ratios), 2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not __debug__:
        parser.error("需要开启断言")
    change = MUTATIONS.get(args.mutation)
    with bc.isolated_browser(PROBE) as (c, token), closing(c.s):
        _, item = typography.seed(token)
        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#production")
        wait(c, "!!q('#pb-episode')", "生产台就绪")
        if change:
            selector, css, label = change
            style = selector + "{" + css + "!important}"
            c.eval(
                f"document.head.appendChild(document.createElement('style')).textContent={json.dumps(style)}"
            )
        try:
            for width, height in [(1440, 900), (390, 844)]:
                bc.viewport(c, width, height)
                c.cmd("Emulation.setTouchEmulationEnabled", enabled=width < 860)
                for theme in ("day", "night"):
                    check(c, item, width, theme, args.screens)
        except AssertionError as exc:
            if (
                not change
                or not exc.args
                or not isinstance(exc.args[0], tuple)
                or exc.args[0][:2] != (selector, label)
            ):
                raise
            print("已拦截", selector, label)
        else:
            assert not change, "未检出变异"


if __name__ == "__main__":
    main()
