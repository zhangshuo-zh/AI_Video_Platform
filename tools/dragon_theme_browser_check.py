"""昼夜登录背景与两处头像。使用临时空库，--mutations 仅修改一次性前端副本。"""

import argparse
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
from gate_viewport_browser_check import click, wait

SCENES = ("bay", "studio", "palace", "loft")
GATE = "#gate:not([hidden]) #gate-login:not([hidden]) #gate-user"
PROBE = (
    bc.FORM_RECORDER
    + """
window.art = (el,pseudo) => getComputedStyle(el,pseudo).backgroundImage;
window.wall = () => art(q('#gate'),'::before');
window.images = () => performance.getEntriesByType('resource').map(e=>e.name)
  .filter(url=>url.includes('/img/dragon/') && !url.includes('avatar-'));
window.loaded = async (bg,w,h) => {
  const img = new Image();
  img.src = bg.slice(5,-2);
  await img.decode();
  return img.naturalWidth===w && img.naturalHeight===h;
};
window.fullColorWall = async () => {
  const url = new URL(wall().slice(5,-2));
  if (url.origin!==location.origin) return false;
  const bytes = await (await fetch(url,{cache:'force-cache'})).arrayBuffer();
  const header = new Uint8Array(bytes,0,26);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
  const version = Array.from(digest.slice(0,6),b=>b.toString(16).padStart(2,'0')).join('');
  // PNG IHDR 的位深与颜色类型：每通道 8 位 RGB，拒绝索引色压缩图。
  return header[24]===8 && header[25]===2 && url.searchParams.get('v')===version;
};
window.settle = () => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
"""
)


def system(c, dark):
    c.cmd(
        "Emulation.setEmulatedMedia",
        features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}],
    )


def sidebar(c, theme):
    assert c.eval(
        """(theme=>{
      const bars=qa('.sidebar .brand-mark'), rect=e=>e.getBoundingClientRect();
      return bars.length===2 && bars.every(e=>visible(e) && art(e).includes('/avatar-'+theme+'.png'))
        && rect(bars[0]).right<=rect(q('#sidebar-toggle')).left+1
        && rect(bars[1]).top>=rect(q('#nav')).bottom-1 && rect(bars[1]).bottom<=innerHeight
        && rect(q('#sidebar-toggle')).right<=rect(q('#sidebar')).right
        && q('#sidebar').scrollWidth<=q('#sidebar').clientWidth+1;
    })('%s')"""
        % theme
    ), "侧栏双头像"
    assert c.eval("""q('#gate').hidden && !q('#gate').dataset.scene && !images().length
      && [q('body'),q('main'),q('#view-root'),...qa('#view-root .view,.card')].every(
        el=>!art(el).includes('/img/dragon/'))"""), "工作区无底图"


def workspace(c, folder):
    bc.viewport(c, 1440, 900)
    system(c, False)
    c.cmd("Page.navigate", url=bc.BASE + "/#production")
    bc.mc.wait_document(c, "production", "#nav .nav-item", 0)
    for theme in ("day", "night"):
        system(c, theme == "night")
        wait(c, "document.documentElement.dataset.theme==='%s'" % theme)
        for _ in range(2):
            sidebar(c, theme)
            mode = c.eval("document.documentElement.dataset.sidebar")
            bc.capture(c, folder, f"nav-{mode}-{theme}")
            click(c, "#sidebar-toggle")
            wait(c, "document.documentElement.dataset.sidebar!=='%s'" % mode)
    bc.viewport(c, 390, 844)
    c.eval("settle()")
    click(c, "#module-menu")
    wait(c, "q('#module-sheet').open && q('#module-sheet').contains(q('#nav'))")
    assert c.eval(
        "visible(q('#module-sheet .brand-mark')) && art(q('#module-sheet .brand-mark')).includes('avatar-night.png')"
    )
    click(c, "[data-menu-close]")
    bc.viewport(c, 1440, 900)
    wait(c, "q('#sidebar').contains(q('#nav'))")
    sidebar(c, "night")
    bc.viewport(c, 1024, 540)
    c.eval("q('#nav').scrollTop=q('#nav').scrollHeight;settle()")
    assert c.eval("""qa('#nav .nav-item').at(-1).getBoundingClientRect().bottom
      <= q('.sidebar-seal').getBoundingClientRect().top"""), "短屏末项"
    bc.viewport(c, 1440, 900)
    click(c, "#user-btn")
    wait(c, "visible(q('#user-menu [data-act=pwd]'))")
    click(c, '#user-menu [data-act="pwd"]')
    wait(c, "visible(q('#gate-old'))")
    assert c.eval("visible(q('#gate-old')) && wall()==='none' && !images().length")
    click(c, "#gate-pcancel")
    wait(c, "q('#gate').hidden")
    c.cmd("Network.deleteCookies", name="fv_session", url=bc.BASE + "/")
    c.eval("window.dispatchEvent(new Event('app:unauthorized'))")
    wait(c, "visible(q('#gate-user')) && q('.app').inert && q('#gate').hasAttribute('data-scene')")
    assert c.eval("!window.__errs.length")
    print("通过 工作区、自动主题、两档侧栏、抽屉归位、改密与会话过期")


def keyboard(c):
    # 只改可见区，保留原布局高度，覆盖键盘平移但不触发 window.resize 的情况。
    for top in (0, 92):
        positions = c.eval(
            """(async top=>{
          const pass=q('#gate-pass'),button=q('#gate-submit');
          pass.focus();
          for(const [k,v] of Object.entries({height:310,offsetTop:top}))
            Object.defineProperty(visualViewport,k,{value:v,configurable:true});
          visualViewport.dispatchEvent(new Event(top?'scroll':'resize'));
          await settle();
          return [pass,button].map(el=>{
            const r=el.getBoundingClientRect();
            return r.top>=top && r.bottom<=top+310 &&
              el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
          });
        })(%d)"""
            % top
        )
        assert all(positions), ("可见视口", top, positions)


def login(c, folder):
    system(c, False)
    for i, scene in enumerate(SCENES):
        bc.viewport(c, 1440, 900)
        # 只控制抽签输入，每组由真实登录入口选出，不直接写场景或主题属性。
        source = f"sessionStorage.removeItem('fv.loginScene'); Math.random=()=>{(i + 0.5) / 4};"
        script = c.cmd("Page.addScriptToEvaluateOnNewDocument", source=source)
        bc.mc.reload_document(c, GATE)
        c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=script["identifier"])
        assert c.eval("q('#gate').dataset.scene") == scene, "场景抽取"
        wait(c, "images().length>0")
        assert c.eval("images().map(url=>new URL(url).pathname.split('/').pop())") == [
            scene + "-day.png"
        ], "按需加载"
        for theme in ("day", "night"):
            if theme == "night":
                click(c, ".gate-theme")
                wait(c, "document.documentElement.dataset.theme==='night'")
            assert c.eval("wall().includes('/%s-%s.png')" % (scene, theme)), "昼夜配对"
            assert c.eval("art(q('.gate .brand-mark')).includes('/avatar-%s.png')" % theme)
            assert c.eval("loaded(wall(),1672,941)") and c.eval(
                "loaded(art(q('.gate .brand-mark')),160,160)"
            )
            assert c.eval("fullColorWall()") is True, "全彩原图与缓存版本"
            for width, height in ((1440, 900), (390, 844), (320, 568)):
                bc.viewport(c, width, height)
                c.eval(
                    "Promise.all(q('#gate').getAnimations({subtree:true}).map(a=>a.finished)).then(settle)"
                )
                assert c.eval("getComputedStyle(q('#gate'),'::before').filter==='none'"), "背景无虚化"
                assert c.eval("""(()=>{
                  const card=getComputedStyle(q('#gate-form'));
                  return card.opacity==='1' && card.backgroundColor.startsWith('rgb(');
                })()"""), "登录框不透明"
                bc.capture(c, folder, f"{scene}-{theme}-{width}")
                layout = c.eval("""[q('#gate').scrollWidth, q('#gate').clientWidth, q('.app').inert,
                  q('#gate-submit').getBoundingClientRect().bottom, q('#gate-form').getBoundingClientRect().top,
                  innerWidth, innerHeight]""")
                scroll, client, inert, bottom, top, vw, vh = layout
                assert (
                    scroll == client == vw
                    and inert
                    and bottom <= vh
                    and (vw > 540 or top >= min(vh * 0.48, vh - 368))
                ), ("登录布局", layout)
            bc.viewport(c, 1440, 900)
        c.eval("q('#gate-user').value='fixture';void 0")
        c.eval("settle()")
        click(c, ".gate-theme")
        wait(c, "document.documentElement.dataset.theme==='day'")
        assert c.eval(
            "q('#gate-user').value==='fixture' && document.documentElement.dataset.themeMode==='auto'"
        )
        assert c.eval("wall().includes('/%s-day.png') && !window.__errs.length" % scene)
        print("通过", scene, "昼夜配对与移动端")
    bc.mc.reload_document(c, GATE)
    assert c.eval("q('#gate').dataset.scene!=='loft'"), "刷新防重"
    system(c, True)
    wait(c, "wall().includes('/'+q('#gate').dataset.scene+'-night.png')")
    system(c, False)
    wait(c, "wall().includes('/'+q('#gate').dataset.scene+'-day.png')")
    c.cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        source="""
      Object.defineProperty(window,'sessionStorage',{get(){throw new Error('unavailable')}});
    """,
    )
    c.cmd("Network.setBlockedURLs", urls=["*/img/dragon/*"])
    bc.mc.reload_document(c, GATE)
    assert c.eval("q('#gate').dataset.scene && q('.app').inert && !window.__errs.length")
    c.eval("Promise.all(q('#gate').getAnimations({subtree:true}).map(a=>a.finished)).then(settle)")
    click(c, "#gate-submit")
    wait(c, "document.activeElement===q('#gate-user') && q('#gate-user').ariaInvalid==='true'")
    bc.viewport(c, 390, 844)
    c.eval("settle()")
    keyboard(c)
    print("通过 刷新防重、存储和图片不可用、键盘遮挡与平移")


def run(folder=None, frontend=None):
    with bc.isolated_browser(PROBE, frontend=frontend) as (c, _), closing(c.s):
        workspace(c, folder)
        login(c, folder)


MUTATIONS = (
    ("css/app.css", "bay-night.png", "bay-day.png", "昼夜配对"),
    ("css/app.css", "bay-day.png?v=", "bay-day.png?old=", "全彩原图与缓存版本"),
    ("css/app.css", "opacity:.91;", "filter:blur(1.5px);opacity:.91;", "背景无虚化"),
    (
        "css/studio-chrome.css",
        ".gate-card {border-color:var(--take-border);background:var(--panel)}",
        ".gate-card {background:transparent}",
        "登录框不透明",
    ),
    (
        "css/navigation.css",
        ".sidebar-seal {order:1;",
        ".sidebar-seal {display:none!important;order:1;",
        "侧栏双头像",
    ),
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    args = parser.parse_args()
    if args.case is not None:
        path, old, new, label = MUTATIONS[args.case]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                run(frontend=copy)
            except AssertionError as err:
                if str(err) != label:
                    raise
                print("已拦截变异", label)
            else:
                raise AssertionError("未检出 " + label)
    else:
        if args.mutations:
            for index in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-B", __file__, "--case", str(index)], check=True)
        run(args.screenshots)
