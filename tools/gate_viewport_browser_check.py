"""隔离浏览器覆盖登录、首次强制改密、刷新后强制改密与主动改密。默认任何检查失败退出 1。"""

import argparse
import base64
import json
import os
import secrets
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path

import production_browser_check as bc

# 只有显式开启长错误开关的两个提交请求使用合成 422，正常登录改密均在一次性测试库完成。
RECORDER = (
    bc.FORM_RECORDER
    + """
window.setLongError = null;
const originalFetch = window.fetch;
window.fetch = (input, init) => {
  const url = new URL(input.url || input,location.href);
  if (window.setLongError && url.pathname === '/api/auth/' + window.setLongError)
    return Promise.resolve(new Response(JSON.stringify({detail:'本地验收 · 请求追踪号 '+ 'N0Space'.repeat(48)}),
      {status:422,headers:{'content-type':'application/json'}}));
  return originalFetch(input,init);
};
"""
)
MEASURE = """(() => {
 const gate=q('#gate'), card=q('#gate-form'), theme=q('.gate-theme');
 const r=el=>el.getBoundingClientRect();
 const controls=qa('#gate input,#gate button').filter(el=>el.getClientRects().length);
 const error=qa('#gate .gate-note,#gate .gate-err').filter(el=>el.getClientRects().length);
 const dimensions=el=>[r(el).x,r(el).y,r(el).width,r(el).height].map(Math.round);
 const scrollable=['scroll','auto'].includes(getComputedStyle(gate).overflowY);
 const maxScroll=gate.scrollHeight-gate.clientHeight;
 const themeOverlap = r(theme).right>r(card).left && r(theme).left<r(card).right && r(theme).bottom>r(card).top;
 const blocked=controls.filter(el=>r(el).top<0||r(el).bottom>innerHeight+(scrollable?maxScroll:0)
   ||r(el).left<0 || r(el).right>gate.clientWidth);
 const errors=error.filter(el=>el.scrollWidth>el.clientWidth || r(el).top<0
   ||r(el).bottom>innerHeight+(scrollable?maxScroll:0));
 return {view:[innerWidth,innerHeight],theme:document.documentElement.dataset.theme,
    themeOverlap,card:dimensions(card),submit:dimensions(q('#gate-login').hidden?q('#gate-psave'):q('#gate-submit')),
    controls:controls.map(el=>el.id||'theme'),overflow:getComputedStyle(gate).overflowY,maxScroll,
    spill:Math.max(gate.scrollWidth-gate.clientWidth,card.scrollWidth-card.clientWidth),
    blocked:blocked.map(el=>el.id),errors:errors.map(el=>el.id),topLoss:Math.max(0,Math.round(-r(card).top)),
    inert:q('.app').inert,jsErrors:window.__errs||[]};
})()"""
SIZES = [
    ("desktop", 1440, 900, "day"),
    ("tablet", 834, 1194, "night"),
    ("phone", 390, 844, "day"),
    ("narrow", 320, 568, "night"),
    ("landscape", 844, 390, "day"),
    ("short", 640, 360, "night"),
    ("keyboard", 390, 310, "day"),
    ("keyboard-wide", 740, 206, "night"),
    ("compact", 320, 256, "day"),
]


def wait(c, expression):
    if bc.wait_for(c, expression, timeout=8) is not True:
        raise AssertionError(expression)


def size(c, w, h, theme="day"):
    c.cmd(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=1,
        mobile=w < 1024,
    )
    c.cmd(
        "Emulation.setTouchEmulationEnabled", enabled=w < 1024, maxTouchPoints=5 if w < 1024 else 1
    )
    c.eval(f"document.documentElement.dataset.theme='{theme}'")
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")


def click(c, selector):
    center = c.eval(
        """(s=>{ const el=q(s); el.scrollIntoView({block:'center'});
      const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
      return el.contains(document.elementFromPoint(x,y))?[x,y]:null; })("""
        + json.dumps(selector)
        + ")"
    )
    if not center:
        raise AssertionError("点击被遮挡 " + selector)
    for action in ("mousePressed", "mouseReleased"):
        c.cmd(
            "Input.dispatchMouseEvent",
            type=action,
            x=center[0],
            y=center[1],
            button="left",
            clickCount=1,
        )


def input_value(c, selector, value):
    c.eval(f"q('{selector}').value={json.dumps(value)};void 0")


def screenshot(c, folder, key):
    filename = key + ".png"
    image = c.cmd("Page.captureScreenshot", format="png", fromSurface=True)
    (folder / filename).write_bytes(base64.b64decode(image["data"]))
    return filename


def matrix(c, folder, rows, mode):
    time.sleep(0.38)
    for device, w, h, theme in SIZES:
        if device.startswith("keyboard"):
            size(c, 390, 844)
            c.eval("q('#gate-login').hidden?q('#gate-new2').focus():q('#gate-pass').focus()")
        size(c, w, h, theme)
        c.eval("""(async()=>{
            const gate=q('#gate');
            await Promise.all(gate.getAnimations({subtree:true}).filter(a=>a.effect.getTiming().iterations!==Infinity)
              .map(a=>a.finished.catch(()=>null)));
            gate.scrollTo(0,0);
            await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        })()""")
        row = c.eval(MEASURE)
        row.update(device=device, mode=mode)
        key = mode + "-" + device
        row["image"] = screenshot(c, folder, key)
        # 验证真实滚轮输入后表单底部可达。scrollIntoView 对 overflow:hidden 也能生效，不能用于此断言。
        c.cmd(
            "Input.dispatchMouseEvent", type="mouseWheel", x=w // 2, y=h // 2, deltaX=0, deltaY=5000
        )
        c.eval("""new Promise(resolve=>{
          const gate=q('#gate'),stop=performance.now()+750;
          const settle=()=>gate.scrollTop+1>=gate.scrollHeight-gate.clientHeight || performance.now()>stop ||
            getComputedStyle(gate).overflowY==='hidden' ? requestAnimationFrame(()=>requestAnimationFrame(resolve))
            : requestAnimationFrame(settle);
          requestAnimationFrame(settle);
        })""")
        foot = c.eval("""(() => {
            const gate=q('#gate');
            const el=qa('#gate button').filter(el=>el.getClientRects().length).at(-1);
            const r=el.getBoundingClientRect(), at=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
            return {scrolled:gate.scrollTop,bottom:Math.round(r.bottom),
                hit:r.top>=0&&r.bottom<=innerHeight&&!!at&&el.contains(at)};
        })()""")
        row.update(foot)
        if row["maxScroll"] and (device in ("short", "keyboard", "compact")):
            row["bottomImage"] = screenshot(c, folder, key + "-bottom")
        row["violations"] = [
            k
            for k, ok in {
                "viewport": row["view"] == [w, h] and row["theme"] == theme,
                "top": row["topLoss"] == 0,
                "covered": not row["themeOverlap"],
                "horizontal": row["spill"] == 0,
                "controls": not row["blocked"],
                "errorText": not row["errors"],
                "wheel": row["hit"],
                "inert": row["inert"],
                "js": not row["jsErrors"],
            }.items()
            if not ok
        ]
        rows.append(row)
        print(key, row["violations"], flush=True)
    size(c, 1440, 900)


def input_checks(c, folder):
    size(c, 390, 310)
    c.eval("q('#gate').scrollTo(0,0)")
    time.sleep(0.25)
    for _ in range(3):
        for i in range(9):
            c.cmd(
                "Input.dispatchTouchEvent",
                type="touchStart" if i == 0 else "touchMove",
                touchPoints=[{"id": 1, "x": 44, "y": 275 - i * 28}],
            )
            time.sleep(0.025)
        c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        time.sleep(0.18)
    touch = c.eval("""(()=>{
        const el=q('#gate-psave'), r=el.getBoundingClientRect();
        return r.bottom<=innerHeight && r.top>=0 &&
          el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    })()""")
    screenshot(c, folder, "touch-end")
    c.eval("q('#gate-old').focus()")
    sequence = []
    for _ in range(3):
        for action in ["keyDown", "keyUp"]:
            c.cmd(
                "Input.dispatchKeyEvent",
                type=action,
                key="Tab",
                code="Tab",
                windowsVirtualKeyCode=9,
            )
        time.sleep(0.12)
        sequence.append(c.eval("document.activeElement.id"))
    submit = c.eval("""(()=>{const r=q('#gate-psave').getBoundingClientRect();
       return r.top>=0 && r.bottom<=innerHeight;})()""")
    screenshot(c, folder, "tab-end")
    size(c, 1440, 900)
    return {
        "touch": touch,
        "sequence": sequence,
        "tab": submit and sequence == ["gate-new", "gate-new2", "gate-psave"],
    }


def drive(c, folder, data):
    rows = data["rows"]
    from db import get_conn

    with get_conn() as conn:
        admin = bc.mc._admin_id()
        username = conn.execute("SELECT username FROM app_user WHERE id=?", (admin,)).fetchone()[0]
        conn.execute("UPDATE app_user SET must_change_password=1 WHERE id=?", (admin,))
    c.cmd("Network.deleteCookies", name="fv_session", url=bc.BASE + "/")
    c.cmd("Page.bringToFront")
    c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
    # 清除会话后，冷启动与刷新都应停在登录闸门。通用 go 等待的是登录后的工作台标题。
    for reload in (False, True):
        previous = c.eval("performance.timeOrigin")
        if reload:
            c.cmd("Page.reload", ignoreCache=True)
        else:
            c.cmd("Page.navigate", url=bc.BASE + "/#production")
        bc.mc.wait_document(c, "production", "#gate:not([hidden]) #gate-login:not([hidden]) #gate-user", previous)
        wait(c, "location.hash==='#production' && visible(q('#gate-user')) && q('.app').inert")
        assert not c.eval("window.__errs"), c.eval("window.__errs")
    matrix(c, folder, rows, "login")
    click(c, "#gate-submit")
    wait(c, "q('#gate-user').ariaInvalid==='true' && document.activeElement===q('#gate-user')")
    input_value(c, "#gate-user", "fixture")
    click(c, "#gate-submit")
    wait(c, "q('#gate-pass').ariaInvalid==='true' && document.activeElement===q('#gate-pass')")
    input_value(c, "#gate-pass", "fixture")
    c.eval("window.setLongError='login'")
    click(c, "#gate-submit")
    wait(c, "visible(q('#gate-err')) && q('#gate-err').innerText.length>300")
    matrix(c, folder, rows, "login-error")
    c.eval("window.setLongError=null")
    password = os.environ["FASTVIDEO_ADMIN_PASSWORD"]
    input_value(c, "#gate-user", username)
    input_value(c, "#gate-pass", password)
    click(c, "#gate-submit")
    wait(c, "visible(q('#gate-new')) && !visible(q('#gate-old')) && !visible(q('#gate-pcancel'))")
    matrix(c, folder, rows, "forced")
    previous = c.eval("performance.timeOrigin")
    c.cmd("Page.reload", ignoreCache=True)
    bc.mc.wait_document(c, "production", "#gate:not([hidden]) #gate-old-wrap:not([hidden]) #gate-old", previous)
    wait(c, "visible(q('#gate-old')) && !visible(q('#gate-pcancel'))")
    matrix(c, folder, rows, "forced-old")
    data["inputChecks"] = input_checks(c, folder)
    click(c, "#gate-psave")
    wait(c, "q('#gate-old').ariaInvalid==='true' && document.activeElement===q('#gate-old')")
    input_value(c, "#gate-old", "fixture")
    click(c, "#gate-psave")
    wait(c, "visible(q('#gate-perr')) && q('#gate-perr').innerText.includes('64')")
    matrix(c, folder, rows, "forced-invalid")
    assert c.eval("q('#gate-new').ariaInvalid==='true'")
    input_value(c, "#gate-new", "fixture")
    click(c, "#gate-psave")
    wait(c, "q('#gate-new2').ariaInvalid==='true' && document.activeElement===q('#gate-new2')")
    c.eval("""q('#gate-new').dispatchEvent(new Event('input',{bubbles:true}))""")
    assert c.eval("q('#gate-new2').ariaInvalid!=='true' && q('#gate-perr').hidden")
    next_password = secrets.token_urlsafe(24)
    input_value(c, "#gate-old", password)
    input_value(c, "#gate-new", next_password)
    input_value(c, "#gate-new2", next_password)
    c.eval("window.setLongError='password'")
    click(c, "#gate-psave")
    wait(c, "visible(q('#gate-perr')) && q('#gate-perr').innerText.length>300")
    matrix(c, folder, rows, "forced-error")
    c.eval("window.setLongError=null")
    size(c, 390, 310)
    click(c, "#gate-psave")
    wait(c, "q('#gate').hidden && !q('.app').inert && document.body.dataset.view==='production'")
    click(c, "#user-btn")
    click(c, "#user-menu [data-act=pwd]")
    wait(c, "visible(q('#gate-old')) && visible(q('#gate-pcancel'))")
    matrix(c, folder, rows, "voluntary")
    size(c, 640, 360, "night")
    click(c, "#gate-pcancel")
    wait(c, "q('#gate').hidden && !q('.app').inert")
    if c.eval("window.__errs.length"):
        raise AssertionError("页面有未捕获异常")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=["no-scroll", "no-wrap"])
    args = parser.parse_args()
    rows = []
    with ExitStack() as stack:
        folder = args.screenshots or Path(stack.enter_context(tempfile.TemporaryDirectory()))
        folder.mkdir(parents=True, exist_ok=True)
        frontend = None
        if args.mutation:
            marker, change, expected = {
                "no-scroll": (
                    "var(--bg);overflow-y:auto;overscroll-behavior:contain;",
                    "var(--bg);overflow-y:hidden;overscroll-behavior:contain;",
                    "controls",
                ),
                "no-wrap": (
                    ".gate-note,.gate-err{overflow-wrap:anywhere}",
                    ".gate-note,.gate-err{overflow-wrap:normal}",
                    "errorText",
                ),
            }[args.mutation]
            frontend = stack.enter_context(bc.mutated_frontend("css/app.css", marker, change))
        c, _ = stack.enter_context(bc.isolated_browser(RECORDER, frontend=frontend))
        stack.enter_context(closing(c.s))
        data = {
            "browser": c.cmd("Browser.getVersion")["product"],
            "rows": rows,
            "mutant": args.mutation,
        }
        try:
            drive(c, folder, data)
        finally:
            data["failures"] = sum(bool(r["violations"]) for r in rows)
            (folder / "results.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    assert len(rows) == 7 * len(SIZES)
    print("总计", len(rows), "失败", data["failures"])
    print(data["inputChecks"])
    if args.mutation:
        assert any(expected in row["violations"] for row in rows), expected
        assert not any("js" in row["violations"] for row in rows)
        print("反向验证命中", expected)
        return 0
    return int(
        data["failures"] > 0 or not data["inputChecks"]["touch"] or not data["inputChecks"]["tab"]
    )


if __name__ == "__main__":
    sys.exit(main())
