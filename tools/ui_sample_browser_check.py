"""公共外观样本。真实平台的首帧主题、组件隔离、滚动、键盘与对比度。"""
import argparse
import json
from pathlib import Path
import re

import production_browser_check as bc
import proto_cdp_check as cdp
from platform_ui_browser_check import key, wait

ROOT = Path(__file__).resolve().parents[1] / "app/frontend"
SAMPLE = (Path(__file__).parent / "ui_sample.html").read_text().split("<!-- sample -->")[1].split("<!-- /sample -->")[0]
PIXELS = re.compile(r"(?:font-size\s*:\s*|\.fontSize\s*=\s*['\x22])[\d.]+px\b", re.I)
PAINT = re.compile(r"(?:color|background(?:-color)?|border-color)\s*:\s*(?:#[a-f0-9]{3,8}\b|(?:rgba?|hsla?)\()", re.I)


def check_sources():
    """约束迁移的公共样式和模板。媒体画布与历史业务样式独立维护。"""
    migrated = [*ROOT.glob("css/ui-*.css"), *ROOT.glob("js/**/*.js"), ROOT / "index.html"]
    for path in migrated:
        text = path.read_text()
        for pattern in (PIXELS, PAINT):
            bad = pattern.search(text)
            assert not bad, (path.relative_to(ROOT), bad.group(), "请复用字号或主题变量")
    source = (ROOT / "index.html").read_text()
    assert source.index("document.documentElement.dataset.theme") < source.index('rel="stylesheet"'), "首屏样式前定主题"
    assert PIXELS.search("font-size:13px") and PAINT.search("background-color:#abc")


BOOT = """
localStorage.setItem('fv.theme', MODE);
window.firstThemes=[];
function probe() {
  const el=document.documentElement;
  if (el && document.body && getComputedStyle(el).getPropertyValue('--sheet')) {
    firstThemes.push([el.dataset.theme, getComputedStyle(el).getPropertyValue('--sheet').trim()]);
  }
  if(firstThemes.length<6) requestAnimationFrame(probe);
}
requestAnimationFrame(probe);
"""

READ = r"""(() => {
  const root=q('#ui-sample'), body=root.querySelector('.modal-body'), box=body.parentNode;
  const title=q('#sample-title'), foot=root.querySelector('footer'), btn=q('#sample-day');
  const style=el=>getComputedStyle(el), rect=el=>el.getBoundingClientRect();
  const visibleText=el=>el.scrollWidth <= el.clientWidth+1 && el.scrollHeight <= el.clientHeight+1;
  const scrollable=el=>/auto|scroll/.test(style(el).overflowY) && el.scrollHeight>el.clientHeight+1;
  const lum=color=>{
    const [r,g,b]=color.match(/\d+/g).slice(0,3).map(n=>n/255).map(n=>n<=0.04045?n/12.92:((n+.055)/1.055)**2.4);
    return r*.2126+g*.7152+b*.0722;
  };
  const token=name=>{
    const el=document.createElement('i');el.style.color='var('+name+')';root.append(el);
    const out=style(el).color;el.remove();return out;
  };
  const ratio=(c1,c2)=>{const [light,dark]=[lum(c1),lum(c2)].sort((a,b)=>b-a);
    return Number(((light+.05)/(dark+.05)).toFixed(3));};
  const primary=style(q('#sample-night'));
  const fills=primary.backgroundImage.match(/rgb\([^)]+\)/g) || [primary.backgroundColor];
  const result={
    theme:document.documentElement.dataset.theme, width:innerWidth, height:innerHeight,
    heading:style(title).fontSize, body:style(body.querySelector('p:not(.t-dim)')).fontSize,
    hit:rect(btn).height, sheet:style(box).backgroundColor, reduced:style(box).animationName==='none',
    buttons:[...foot.children].every(visibleText), title:visibleText(title),
    bottom:rect(foot).bottom<=innerHeight && rect(title).top>=0 && rect(body).bottom<=rect(foot).top+1,
    overflow:Math.max(...[root,box,body,foot].map(el=>el.scrollWidth-el.clientWidth)),
    scrolling:[root,box,body].filter(scrollable).length, scroll:scrollable(body),
    helper:ratio(token('--ink-3'),token('--field-hi')), primary:Math.min(...fills.map(fill=>ratio(primary.color,fill)))
  };
  body.scrollTop=body.scrollHeight;
  result.reachable=rect(body.lastElementChild).bottom <= rect(foot).top+1 && body.clientHeight>36;
  return result;
})()"""


def show(c):
    c.eval("""(async () => {
      const ui=await import('/js/util.js');
      document.body.insertAdjacentHTML('beforeend', SAMPLE);
      const modal=q('#ui-sample'); modal.hidden=true;
      ui.bindModalDismiss(modal,()=>{modal.hidden=true;});
      ui.openModal(modal,q('#sample-day'),q('#sample-back'));
    })()""".replace("SAMPLE", json.dumps(SAMPLE)))
    wait(c, "document.activeElement===q('#sample-day')", "初始焦点")
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")


def sample(c, width, height, screens, route, mutation):
    bc.viewport(c, width, height)
    c.eval("""document.body.insertAdjacentHTML('beforeend','<button id="sample-back">返回</button>')""")
    show(c)
    if route == "projects" and width == 640:
        before = c.eval("scrollY")
        c.cmd("Input.dispatchMouseEvent", type="mouseWheel", x=4, y=30, deltaX=0, deltaY=220)
        c.eval("new Promise(r=>setTimeout(r,180))")
        assert c.eval("scrollY") == before, "遮罩不可滚动背景"
    if mutation:
        c.eval("""(() => {
          const s=document.createElement('style'); s.textContent=MUTATION;document.head.appendChild(s);
        })()""".replace("MUTATION", json.dumps(MUTATIONS[mutation][0])))
    data = c.eval(READ)
    print(route, data, flush=True)
    assert data["title"] and data["buttons"] and not data["overflow"], "文字裁切"
    assert data["bottom"] and data["reachable"], "底部操作可达"
    assert data["scrolling"] == int(data["scroll"]), "双滚动"
    assert data["heading"] == "18px" and data["body"] == "14px", "字号层级"
    assert data["hit"] >= (44 if width <= 640 else 36) and data["reduced"], "触屏尺寸和减少动态"
    assert min(data["helper"], data["primary"]) >= 4.5, "文字对比度"
    if screens and route == "projects":
        c.eval("q('#ui-sample .modal-body').scrollTop=0")
        bc.capture(c, screens, f"{data['theme']}-{width}-{height}")
    key(c, "Tab", shift=True)
    wait(c, "document.activeElement===q('#sample-night')", "逆向循环")
    key(c, "Tab")
    wait(c, "document.activeElement===q('#sample-day')", "正向循环")
    key(c, "Escape")
    wait(c, "document.activeElement===q('#sample-back')", "关闭回焦")
    c.eval("q('#sample-back').remove();q('#ui-sample').remove()")
    if width == 640 and route == "projects":
        assert c.eval("getComputedStyle(document.documentElement).overflowY !== 'hidden'"), "关闭后应恢复页面滚动"
    return data


MUTATIONS = {
    "clip": ("#sample-title{width:30px;white-space:nowrap;overflow:hidden}", "文字裁切"),
    "scroll": ("#ui-sample{overflow-y:scroll}#ui-sample .modal-body{max-height:120px}#ui-sample::after{content:'';height:300vh}", "双滚动"),
    "contrast": ("#ui-sample{--ink-3:var(--field-hi)}", "文字对比度"),
}


def check_parallel():
    """同一 PID 同时启动两个浏览器，原端口取模规则下两次必然相同。"""
    first, a = cdp.launch_browser()
    try:
        a.eval("document.title='窗口一'")
        second, b = cdp.launch_browser()
        try:
            b.eval("document.title='窗口二'")
            assert a.eval("document.title") == "窗口一" and b.eval("document.title") == "窗口二"
            port = a.s.getpeername()[1]
            assert port != b.s.getpeername()[1]
            try:
                cdp._owned_page(port, "/devtools/browser/not-this-profile")
            except RuntimeError as exc:
                assert "会话与本次验收不符" in str(exc)
            else:
                raise AssertionError("不能接受不匹配的调试会话")
        finally:
            bc.mc.H.stop(second)
        assert a.eval("document.title") == "窗口一"
        print("两个浏览器的内容与端口独立，错误身份被拒，关闭其一不影响另一个")
    finally:
        bc.mc.H.stop(first)


def run(screens=None, mutation=None):
    check_sources()
    if not mutation:
        check_parallel()
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
    with bc.isolated_browser(bc.FORM_RECORDER) as (c, _token):
        for mode, expected, system in (("night", "night", "light"), ("day", "day", "dark"),
                                       ("auto", "night", "dark"), ("auto", "day", "light")):
            c.cmd("Emulation.setEmulatedMedia", features=[
                {"name": "prefers-color-scheme", "value": system},
                {"name": "prefers-reduced-motion", "value": "reduce"}])
            boot = c.cmd("Page.addScriptToEvaluateOnNewDocument", source=BOOT.replace("MODE", json.dumps(mode)))
            bc.mc.go(c, bc.BASE + "/#projects")
            wait(c, "!!q('#btn-new-project') && firstThemes.length===6", "首帧可测")
            frames = c.eval("firstThemes")
            sheet = "#fff" if expected == "day" else "#0f1116"
            assert all(pair == [expected, sheet] for pair in frames), ("首帧主题", frames)
            c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=boot["identifier"])
            if mode == "auto":
                continue
            prior = None
            for w, h in [(1280, 720), (390, 600), (320, 568), (640, 360)]:
                prior = sample(c, w, h, screens, "projects", mutation)
            c.eval("location.hash='#generate'")
            wait(c, "!!q('#gen-project')", "生成中心就绪")
            assert sample(c, 640, 360, None, "generate", None) == prior, "页面样式污染"
            c.eval("location.hash='#projects'")
            wait(c, "!!q('#btn-new-project')", "返回项目")
            assert sample(c, 640, 360, None, "projects", None) == prior, "返回页面样式污染"
        assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("两种手动主题和两种跟随系统首帧、12 组外观与键盘回归通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        try:
            run(mutation=args.mutation)
        except AssertionError as err:
            if str(err) != MUTATIONS[args.mutation][1]:
                raise
            print("已拦截", err)
        else:
            raise AssertionError("未发现变异")
    else:
        run(args.screenshots)
