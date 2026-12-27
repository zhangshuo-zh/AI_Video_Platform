"""手机、平板逐镜核对和回执关联。仅用隔离空库及本机色片；变异只作用于静态副本。"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc
import production_cost_browser_check as cost
import shot_desk_browser_check as desk

MUTATIONS = (
    ("js/shot-desk.js", "stacked.matches && form", "false && form", "签字后翻镜"),
    ("js/views/shot-workbench.js", "      syncExplanations();", "", "说明保持"),
    (
        "js/production-cost.js",
        "      edits.delete(id);\n      await load();",
        "      edits.clear();\n      await load();",
        "跨行草稿",
    ),
    ("js/production-cost.js", "receipts.findIndex(missing)", "0", "仅定位未关联"),
    (
        "css/shot-desk.css",
        ".sd-screen { position:sticky; top:56px;",
        ".sd-screen { position:static; top:56px;",
        "横屏对照画面",
    ),
)
RECORDER = (
    bc.FORM_RECORDER
    + """
window.centerHit = el => {
 if (!el) return false;
 const r=el.getBoundingClientRect();
 return r.width>0 && r.height>0 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
};
window.trustedClicks = [];
document.addEventListener('click', ev => {
 if(ev.isTrusted) trustedClicks.push(ev.target.closest('button'));
}, true);
"""
)


def settle(c):
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")


def tap(c, selector):
    settle(c)
    target = json.dumps(selector)
    coord = c.eval(f"""(()=>{{
      const el=window.touchTarget=q({target});
      if(!centerHit(el)||el.disabled) return null;
      const r=el.getBoundingClientRect();
      trustedClicks.length=0;
      return {{x:r.x+r.width/2,y:r.y+r.height/2}};
    }})()""")
    assert coord, (selector, "触点被遮挡")
    c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[coord])
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert bc.wait_for(c, "trustedClicks.length===1 && trustedClicks[0]===touchTarget"), selector


def shot_check(c, token, out):
    shots = desk.seed(token)
    bc.viewport(c, 390, 844)
    c.cmd("Page.navigate", url=f"{bc.BASE}/#shot/0/a{shots[0][0]}")
    assert bc.wait_for(
        c, "q('#sw-review-target video')?.readyState>=2 && !!q('[data-step=next]')"
    ), c.eval("[location.hash,window.__errs,q('#sw-review-target video')?.readyState]")
    c.eval("""window.player=q('#sw-review-target video'); player.currentTime=0.4;
      window.note=q('#sw-review-note');note.value='校对中';note.dispatchEvent(new Event('input'))""")
    assert bc.wait_for(c, "!player.seeking && player.currentTime>.35")
    assert c.eval("q('[data-jsign=approved]').disabled && centerHit(player)")
    assert c.eval("!!q('.sd-inspector + .sd-rail')"), "签字后翻镜"
    tap(c, ".sd-check-jump")
    assert c.eval("centerHit(q('.sd-explain')) && !visible(q('#sd-human p'))")
    tap(c, ".sd-explain")
    assert c.eval(
        "visible(q('#sd-human p')) && q('.sd-explain').getAttribute('aria-expanded')==='true'"
    )
    tap(c, "#sd-human [data-state=issue]")
    assert bc.wait_for(
        c, "q('#sd-human [data-state=issue].primary') && !q('#sw-checks[aria-busy]')"
    )
    assert c.eval(
        "visible(q('#sd-human p')) && q('.sd-explain').getAttribute('aria-expanded')==='true'"
    ), "说明保持"
    assert c.eval("q('[data-jsign=approved]').disabled && visible(q('[data-jsign=returned]'))")
    tap(c, ".sd-explain")
    tap(c, "#sd-human [data-state=pass]")
    assert bc.wait_for(c, "q('#sd-human [data-state=pass].primary') != null")
    assert c.eval("!visible(q('#sd-human p')) && q('[data-jsign=approved]').disabled")
    tap(c, ".sd-to-picture")
    settle(c)
    assert c.eval("centerHit(player)")
    for w, h in [
        (320, 568),
        (390, 844),
        (729, 900),
        (730, 900),
        (768, 1024),
        (834, 1194),
        (844, 390),
        (960, 1024),
        (961, 1024),
        (1194, 834),
        (1366, 1024),
        (1440, 960),
    ]:
        bc.viewport(c, w, h)
        c.eval("window.scrollTo(0,0)")
        settle(c)
        assert c.eval("!!q('.sd-inspector + .sd-rail')") == (w <= 729), (w, "横竖屏顺序")
        assert c.eval("""player===q('#sw-review-target video') && player.currentTime>.35 &&
          note===q('#sw-review-note') && note.value==='校对中' && qa('.sd-rail').length===1 &&
          [document.documentElement,q('.sd-inspector'),q('.sd-rail'),q('#sw-checks')]
          .every(e=>e.scrollWidth<=e.clientWidth+1) && centerHit(player)"""), (
            w,
            "保留播放器与草稿",
        )
        if w in (768, 834):
            assert c.eval(
                "qa('#sd-human .btn').every(centerHit) && centerHit(q('[data-step=next]'))"
            ), "平板核对同屏"
        if w == 844:
            c.eval("q('.sd-decisions').scrollIntoView({block:'end'})")
            settle(c)
            assert c.eval("""centerHit(player) && centerHit(q('[data-step=next]'))
              && centerHit(q('[data-jsign=returned]'))"""), "横屏对照画面"
        if w > 1366:
            assert c.eval("visible(q('#sd-human p')) && !visible(q('.sd-explain'))")
        if out:
            bc.capture(c, out, f"shot-{w}")
    assert not c.eval("window.__errs")
    print("逐镜核对、换向与只改一项时禁签通过", flush=True)


def receipt_check(c, token, out):
    with TemporaryDirectory() as temp:
        file, _, url = cost.seed(token, Path(temp), None)
        bc.viewport(c, 390, 844)
        bc.mc.go(c, bc.BASE + "/#production")
        assert bc.wait_for(c, "visible(q('#pb-production-cost'))")
        c.eval("q('#pb-production-cost').click()")
        assert bc.wait_for(c, "visible(q('#pcost-open'))")
        bc.choose_file(c, "#pcost-file", file)
        assert bc.wait_for(c, "visible(q('#pcost-confirm'))")
        c.eval("q('#pcost-confirm').click()")
        assert bc.wait_for(c, "qa('[data-pcost-save]').length===2 && visible(q('#pcost-pending'))")
        tap(c, "#pcost-pending")
        assert c.eval(
            "document.activeElement===q('[data-pcost-link]') && centerHit(document.activeElement)"
        )
        c.eval("""window.pick=(el,value)=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))};
          const fields=qa('[data-pcost-link]'); pick(fields[0],'0'); pick(fields[1],fields[1].options[2].value);
          window.choice=fields[1].value""")
        tap(c, "[data-pcost-save]")
        assert bc.wait_for(c, "q('#pcost-status').textContent.includes('素材关联已更新')")
        assert c.eval(
            "qa('[data-pcost-link]')[1].value===choice && !qa('[data-pcost-save]')[1].disabled"
        ), "跨行草稿"
        assert c.eval(
            "q('[data-pcost-save]').disabled && q('#pcost-pending').textContent.includes('1')"
        )
        tap(c, "#pcost-pending")
        assert c.eval("document.activeElement===qa('[data-pcost-link]')[1]"), "仅定位未关联"
        c.eval("pick(q('#pcost-filter'),'used');pick(q('#pcost-filter'),'external')")
        assert c.eval("qa('[data-pcost-link]')[1].value===choice"), "筛选保留"
        tap(c, "#pcost-pending")
        if out:
            bc.capture(c, out, "receipts")
        tap(c, "[data-pcost-save]:not(:disabled)")
        assert bc.wait_for(
            c,
            "q('#pcost-pending').hidden && q('#pcost-status').textContent.includes('素材关联已更新')",
        )
        assert bc.api(url, token)["summary"]["outcomes"] == {"used": 1, "unused": 1}
        tap(c, "#pcost-top")
        assert c.eval("q('.pcost-dialog .modal-body').scrollTop===0")
        tap(c, "#pcost-details")
        assert c.eval("centerHit(q('#pcost-filter'))")
        assert not c.eval("window.__errs")
        print("逐笔保存、未关联定位、未提交选择与采用关系通过", flush=True)


def run(frontend, out, checks):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        for check in checks:
            check(c, token, out)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不允许关闭断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.case is not None:
        path, old, new, tag = MUTATIONS[args.case]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                run(
                    copy,
                    None,
                    [receipt_check if path.endswith("production-cost.js") else shot_check],
                )
            except AssertionError as error:
                assert str(error) == tag, error
                print("精确拦截", tag)
            else:
                raise AssertionError("未拦截 " + tag)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, __file__, "--case", str(i)], check=True)
        run(None, args.screenshots, [shot_check, receipt_check])
