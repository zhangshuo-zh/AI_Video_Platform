"""临时空库 + 真实 Chrome 验收分镜表和故事板画廊的调序、更多菜单与权限。"""
from __future__ import annotations

import argparse
import json
import time

import production_browser_check as bc
from nav_keyboard_browser_check import press

mc = bc.mc
RECORDER = r"""
window.q = selector => document.querySelector(selector);
window.qa = selector => [...document.querySelectorAll(selector)];
window.order = () => qa('[data-shot-list] [data-sid]').map(el => +el.dataset.sid);
window.writes = [];
const send = window.fetch;
window.fetch = async (url, opts) => {
  if (!/\/shots(\/\d+)?(\/(?:reorder|duplicate))?$/.test(new URL(url, location.origin).pathname)
      || !['POST','PUT','DELETE'].includes(opts?.method)) return send(url, opts);
  const entry = {url:String(url), method:opts.method, body:opts.body && JSON.parse(opts.body)};
  writes.push(entry);
  if (window.rejectNext) {
    window.rejectNext = false;
    await new Promise(resolve => { window.releaseWrite = resolve; });
    return Response.json({detail:'模拟暂时不可写'}, {status:503});
  }
  const res = await send(url, opts);
  entry.status = res.status;
  return res;
};
"""


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="分镜调序验收")
    eid = post(f"/api/projects/{pid}/episodes", title="第一集")
    path = f"/api/episodes/{eid}/shots"
    ids = [post(path, summary=summary, prompt="朝着远山行进", duration=4)
           for summary in ("松林俯拍", "穿过林间", "驻足回眸", "远山渐亮")]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return path, ids


def wait(c, expression):
    assert bc.wait_for(c, expression, timeout=6), (expression, c.eval("[location.hash,window.__errs,writes]"))


def mouse(c, kind, point):
    fields = {"buttons": 1 if kind != "mouseReleased" else 0}
    if kind != "mouseMoved":
        fields.update(button="left", clickCount=1)
    c.cmd("Input.dispatchMouseEvent", type=kind, x=point[0], y=point[1], **fields)


def drag(c, selector, target, cancel=False):
    def center(css):
        return c.eval(f"""(() => {{
          const r=q('{css}').getBoundingClientRect();return [r.x+r.width/2, r.y+r.height/2];
        }})()""")
    start = center(selector)
    end = center(target)
    for x, y in [start, end]:
        assert 0 < x < 1440 and 0 < y < 940, (selector, target, start, end)
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=start[0], y=start[1], buttons=0)
    time.sleep(.2)
    mouse(c, "mousePressed", start)
    mouse(c, "mouseMoved", [(a + b) / 2 for a, b in zip(start, end)])
    mouse(c, "mouseMoved", end)
    if cancel:
        press(c, "Escape")
    mouse(c, "mouseReleased", end)


def alt_arrow(c, direction):
    code = 38 if direction == "ArrowUp" else 40
    for kind in ("keyDown", "keyUp"):
        c.cmd("Input.dispatchKeyEvent", type=kind, key=direction, code=direction, modifiers=1,
              windowsVirtualKeyCode=code, nativeVirtualKeyCode=code)


def check_list(c, token):
    path, ids = seed(token)
    a, b, d, e = ids
    c.cmd("Emulation.setDeviceMetricsOverride", width=1440, height=940, deviceScaleFactor=1, mobile=False)
    mc.go(c, f"{mc.BASE}/#writing/2")
    wait(c, "!!q('[data-edit-shot]')")
    assert c.eval("!!q('[data-shot-more]') && !q('tr[data-sid] [data-del-shot]')"), "复制与删除没有收进菜单"

    def saved():
        return [shot["id"] for shot in bc.api(path, token)]

    def verify(expected):
        wait(c, f"JSON.stringify(order()) === JSON.stringify({json.dumps(expected)})")
        assert saved() == expected, ("服务器镜序和页面不一致", saved(), expected)
        assert not c.eval("window.__errs"), c.eval("window.__errs")

    def focus(css):
        c.eval(f"q('{css}').focus()")

    def click(css):
        c.eval(f"q('{css}').click()")

    def toggle(view):
        click(f'[data-shot-view="{view}"]')
        wait(c, f"""!!q('[data-shot-list="{view}"]')""")

    def layout(width, theme):
        c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=940, deviceScaleFactor=1, mobile=False)
        c.eval(f"document.documentElement.dataset.theme='{theme}'")
        c.eval("window.scrollTo(0,0)")
        time.sleep(.23)
        metrics = c.eval("""(() => {
          const list=q('[data-shot-list]');
          const box=list.getBoundingClientRect();
          return {over:list.scrollWidth-list.clientWidth, page:document.documentElement.scrollWidth-innerWidth,
            bad:qa('.shot-actions').some(el=>{
              const buttons=[...el.querySelectorAll('button')];
              return buttons.length !== 4 || buttons.some(b=>{
                const r=b.getBoundingClientRect();
                return r.width===0 || r.left < box.left || r.right > box.right || r.left<0 || r.right>innerWidth;
              });
            })};
        })()""")
        assert metrics["over"] <= 1 and metrics["page"] <= 1 and not metrics["bad"], (width, theme, metrics)
        click(f'#shot-more-{a}')
        assert c.eval("""(() => { const r=q('#shot-list-menu').getBoundingClientRect();
          return r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight && r.height>0;
        })()"""), ("菜单被裁切", width, theme)
        press(c, "Escape")

    verify(ids)
    assert c.eval("qa('.shot-actions').every(el=>!!el.querySelector('[data-edit-shot]')"
                  " && !!el.querySelector('[data-shot-wb]') && !!el.querySelector('[data-gen-shot]'))")
    focus(f"#shot-more-{a}")
    press(c, "Enter")
    assert c.eval("+document.activeElement.dataset.dupShot") == a
    assert c.eval(f"""q('#shot-list-menu [data-move-shot="{a}"][data-dir=up]').disabled""")
    press(c, "ArrowDown")
    assert c.eval("+document.activeElement.dataset.shotAudio") == a, "键盘未到达本镜配音"
    press(c, "ArrowDown")
    assert c.eval("[+document.activeElement.dataset.moveShot, document.activeElement.dataset.dir]") == [
        a, "down"
    ], "键盘未跳过禁用项"
    press(c, "ArrowDown")
    assert c.eval("+document.activeElement.dataset.delShot") == a
    press(c, "Escape")
    assert c.eval("q('#shot-list-menu').hidden && document.activeElement.id") == f"shot-more-{a}", "关闭未归还焦点"
    assert c.eval("!writes.length")
    print("通过 · 主要动作常驻，菜单键盘跳过边界项，退出归还焦点")

    focus(f"#shot-sort-{b}")
    alt_arrow(c, "ArrowUp")
    verify([b, a, d, e])
    assert c.eval("writes[0].body.expected_shot_ids") == ids, "原始顺序未传给后端"
    assert c.eval("document.activeElement.id") == f"shot-sort-{b}"
    click(f"#shot-sort-{b}")
    click("[data-dir=down]")
    verify(ids)
    print("通过 · 键盘调整后焦点跟随同一镜，点击镜号也可单步调序")

    drag(c, f'[data-sid="{a}"] .shot-summary', f'[data-sid="{d}"] .shot-summary')
    drag(c, f"#shot-sort-{a}", f"#shot-sort-{d}", cancel=True)
    assert c.eval("writes.length===2 && !q('[data-moving]') && q('#shot-list-menu').hidden"), "取消拖动仍然写入"
    drag(c, f"#shot-sort-{a}", f"#shot-sort-{d}")
    verify([b, d, a, e])
    assert c.eval("writes.length===3 && q('#shot-list-menu').hidden")
    print("通过 · 内容区拖动无副作用，Esc 取消，拖动手柄跨行后只写一次")

    click(f'[data-pick-shot="{a}"]')
    # 另一会话先写入新顺序，原页面的键盘操作必须返回冲突再刷新。
    bc.api(f"{path}/reorder", token, "PUT", {"shot_ids": ids})
    focus(f"#shot-sort-{a}")
    alt_arrow(c, "ArrowDown")
    verify(ids)
    assert c.eval("writes.at(-1).status===409 && q('#shot-order-status').textContent.includes('核对')")
    assert c.eval(f"""q('[data-pick-shot="{a}"]').checked""")
    assert c.eval("writes.length") == 4, "旧操作被自动重放"
    click("#shot-batch-clear")
    print("通过 · 两次真实调序冲突返回 409，按服务器重读，保留已选镜头")

    c.eval("window.rejectNext=true")
    focus(f"#shot-sort-{b}")
    alt_arrow(c, "ArrowUp")
    wait(c, "!!window.releaseWrite")
    alt_arrow(c, "ArrowDown")
    assert c.eval("writes.length===5 && !!q('[data-shot-list][aria-busy]')"), "保存期间重复发起调序"
    c.eval("releaseWrite()")
    wait(c, "!q('[data-shot-list][aria-busy]') && q('#shot-order-status').textContent.includes('未确认')")
    verify(ids)
    print("通过 · 模拟写入延迟与 503 时不重复提交、不提前重排，失败后仍可操作")

    click(f"#shot-more-{d}")
    click("[data-dup-shot]")
    wait(c, "order().length===5")
    duplicated = saved()[3]
    assert duplicated not in ids
    verify([a, b, d, duplicated, e])
    click(f"#shot-more-{duplicated}")
    click("[data-del-shot]")
    wait(c, "!!q('[data-d-ok]')")
    assert c.eval("q('[data-d-body]').textContent.includes('驻足回眸')"), "删除未点名目标"
    click("[data-d-cancel]")
    wait(c, "q('[data-d-ok]').closest('.modal').hidden")
    assert not c.eval("writes.some(r=>r.method==='DELETE')"), "取消删除仍然写入"
    click(f"#shot-more-{duplicated}")
    click("[data-del-shot]")
    click("[data-d-ok]")
    verify(ids)
    print("通过 · 更多菜单复制到下一镜，删除点名确认，取消未写入")

    for width, theme in [(1440, "day"), (390, "night")]:
        layout(width, theme)
    toggle("grid")
    layout(390, "day")
    layout(1440, "night")
    drag(c, f"#shot-sort-{b}", f"#shot-sort-{a}")
    verify([b, a, d, e])
    assert c.eval("!!q('.sb-card [data-shot-more]')")

    toggle("table")
    layout(390, "night")
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=1)
    c.eval("""q('[data-shot-list]').scrollIntoView({block:'start',behavior:'instant'});
      window.scrollBy({top:-175,behavior:'instant'})""")
    points = c.eval("""qa('[data-shot-grip]').slice(0,2).map(btn=>{
      const r=btn.getBoundingClientRect();return {x:r.x+r.width/2, y:r.y+r.height/2};
    })""")
    c.eval("""window.touches=[];['pointerdown','pointermove','pointerup','pointercancel','lostpointercapture']
      .forEach(type=>document.addEventListener(type,e=>{
        if (e.pointerType==='touch') touches.push([e.type,e.target.id,e.buttons,e.clientY,e.isPrimary,
          q('[data-moving]')?.dataset.sid,q('[data-insert]')?.dataset.sid]);
      }, true))""")
    assert c.eval(f"""({json.dumps(points)}).every(p=>
      !!document.elementFromPoint(p.x,p.y)?.closest('[data-shot-grip]'))"""), points
    c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[points[0]])
    c.cmd("Input.dispatchTouchEvent", type="touchMove",
          touchPoints=[{**points[0], "y": (points[0]["y"] + points[1]["y"]) / 2}])
    c.cmd("Input.dispatchTouchEvent", type="touchMove", touchPoints=[points[1]])
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert bc.wait_for(c, f"order()[0]==={a}", 2), (points, c.eval("touches"))
    verify(ids)
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=False)
    toggle("grid")
    print("通过 · 表格与画廊在双主题无裁切，1440px 跨列鼠标拖动与 390px 触屏拖动落库")
    focus("#shot-batch-media")
    click("#shot-batch-media")
    wait(c, "!q('#batch-media').hidden && q('#batch-media').contains(document.activeElement)")
    press(c, "Escape")
    wait(c, "q('#batch-media').hidden && document.activeElement===q('#shot-batch-media')")

    # 在浏览器内收窄已获权限验证显示保护，不修改服务端账号与权限表。
    c.eval("""(async()=>{const {store}=await import('/js/store.js');
      store.permissions=store.permissions.filter(p=>!['doc:write','job:submit'].includes(p)); })()""")
    toggle("table")
    assert c.eval("""!!q('[data-shot-wb]') && !q('#shot-batch-media, #batch-media') &&
      !q('[data-shot-grip], [data-shot-more], [data-edit-shot], [data-gen-shot], [data-del-ep], #ep-status')""")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 只读视图保留工作台，隐藏分集与分镜写操作")


MUTATIONS = {
    "focus": ("row-menu.js", "restore && button.isConnected", "false && button.isConnected", "关闭未归还焦点"),
    "escape": ("list-reorder.js", "e.key === 'Escape' && drag", "e.key === 'Escape' && false", "取消拖动仍然写入"),
    "snapshot": ("views/writing-shot-actions.js", "reorderShots(episodeId, next, ids)",
                 "reorderShots(episodeId, next)", "原始顺序未传给后端"),
}


def main(frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (cdp, session):
        check_list(cdp, session)


def verify_mutation(name):
    """只给本次临时服务提供变异版静态资源，原项目文件和正常服务不受影响。"""
    file, old, new, expected = MUTATIONS[name]
    with bc.mutated_frontend("js/" + file, old, new) as frontend:
        try:
            main(frontend)
        except AssertionError as exc:
            assert expected in str(exc), (expected, exc)
            print(f"成功拦截 · {expected}")
        else:
            raise AssertionError(f"未拦截变异 · {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutation", choices=tuple(MUTATIONS))
    mutation = parser.parse_args().mutation
    if mutation:
        verify_mutation(mutation)
    else:
        main()
