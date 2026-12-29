"""手机制作工具、手机和平板逐镜核对与回执关联。仅用隔离空库及本机色片；变异只作用于静态副本。"""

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
    ("js/shot-desk.js", "seek(form.querySelector('.sc-pending') || form)", "seek(form)", "直达未看"),
    ("js/views/review-checklist.js", "'必看' : '选查'", "'必看' : '必看'", "选查不冒充必看"),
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
    ("css/cut-board.css", "min-height:150px", "min-height:210px", "手机推荐操作完整可点"),
    ("js/studio/director.js", "host.append(button);", "", "七个工具均可触达"),
    ("js/production-tools.js", "!inQueue ||", "true ||", "切集期间禁开旧成本"),
    ("js/production-tools.js", "selected == null || ", "", "未选集仍能打开首集成本"),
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
    fragment = f"shot/0/a{shots[0][0]}"
    c.cmd("Page.navigate", url=f"{bc.BASE}/#{fragment}")
    # 冷启动先确认本镜播放器挂载，再单独检查首帧已解码和逐帧操作可用。
    bc.mc.wait_document(c, fragment, "#sw-review-target video", 0)
    assert bc.wait_for(
        c, "q('#sw-review-target video')?.readyState>=2 && !!q('[data-step=next]')"
    ), c.eval("[location.hash,window.__errs,q('#sw-review-target video')?.readyState]")
    c.eval("""window.player=q('#sw-review-target video'); player.currentTime=0.4;
      window.note=q('#sw-review-note');note.value='校对中';note.dispatchEvent(new Event('input'))""")
    assert bc.wait_for(c, "!player.seeking && player.currentTime>.35")
    assert c.eval("q('[data-jsign=approved]').disabled && centerHit(player)")
    assert c.eval("!!q('.sd-inspector + .sd-rail')"), "签字后翻镜"
    assert c.eval("""q('.sd-check-title strong').innerText.includes('必看 0/4') &&
        qa('#sd-human .sd-requirement').map(n=>n.innerText).join()==='必看,必看,必看,必看,选查' &&
        qa('#sd-human .sd-state').filter(n=>n.innerText==='未看').length===5"""), "选查不冒充必看"
    assert c.eval("""q('#sw-create #sw-episode-audio') && !q('#sw-generate.primary') &&
        q('.sd-check-jump.primary').innerText.includes('定位未看') &&
        ['[data-wall]', '[data-screen]'].every(s=>q(s).getBoundingClientRect().top>=player.getBoundingClientRect().bottom)""")
    tap(c, ".sd-check-jump")
    assert c.eval("""document.activeElement===q('#sd-human > li:first-child') &&
        centerHit(q('.sc-pending')) && centerHit(q('.sd-to-picture'))"""), "直达未看"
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
    assert c.eval("""q('[data-jsign=approved]').disabled && visible(q('[data-jsign=returned]')) &&
        visible(q('[data-jsign=rejected]')) && q('.sd-check-title strong').innerText.includes('必看 1/4') &&
        q('#sd-human .sd-state').innerText==='不合格'""")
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
    bc.viewport(c, 390, 844)
    settle(c)
    tap(c, ".sd-check-jump")
    assert c.eval("document.activeElement===q('#sd-human > li:nth-child(2)') && centerHit(q('.sd-to-picture'))")
    tap(c, "#sd-human > li:last-child [data-state=na]")
    assert bc.wait_for(c, """q('#sd-human > li:last-child .sd-state')?.innerText==='不适用' &&
        q('.sd-check-title strong').innerText.includes('必看 1/4') && q('[data-jsign=approved]').disabled""")
    for done in range(2, 5):
        tap(c, ".sc-pending [data-state=pass]")
        assert bc.wait_for(c, f"""q('.sd-check-title strong').innerText.includes('必看 {done}/4') &&
            q('[data-jsign=approved]').disabled===({done}<4)""")
    assert c.eval("""!q('.sc-find,.sc-pending,.sd-check-jump.primary') && q('[data-jsign=approved].primary') &&
        player===q('#sw-review-target video') && note.value==='校对中' && !window.__errs.length""")
    print("逐镜核对、换向、直达未看、选查不计数和签字门槛通过", flush=True)

    context = bc.api("/api/context", token)
    sid, job = shots[1]
    bc.api(f"/api/projects/{context['project_id']}/audio-clips", token, "POST", {
        "episode_id": context["episode_id"], "shot_id": sid, "kind": "dialogue",
        "speaker": "旅人", "text": "请等一等。",
    })
    c.cmd("Page.navigate", url=f"{bc.BASE}/#shot/0/a{sid}")
    assert bc.wait_for(c, f"""+q('#sw-review-target')?.dataset.reviewJob==={job} &&
        q('.sd-check-title strong')?.innerText.includes('必看 0/5') &&
        q('#sd-human li:last-child .sd-requirement')?.innerText==='必看' &&
        q('[data-jsign=approved]').disabled""")
    assert bc.wait_for(c, "q('#sw-review-target video')?.readyState>=2")
    c.eval("q('.sd-check-jump').scrollIntoView({behavior:'instant',block:'center'})")
    tap(c, ".sd-check-jump")
    for done in range(1, 6):
        tap(c, ".sc-pending [data-state=pass]")
        assert bc.wait_for(c, f"""q('.sd-check-title strong').innerText.includes('必看 {done}/5') &&
            q('[data-jsign=approved]').disabled===({done}<5)""")
    assert c.eval("!q('.sc-find,.sc-pending,.sd-check-jump.primary') && !window.__errs.length")
    print("有台词时第五项必看，4/5 锁定、5/5 放行通过", flush=True)


def receipt_check(c, token, out):
    with TemporaryDirectory() as temp:
        file, _, url = cost.seed(token, Path(temp), None)
        bc.viewport(c, 390, 844)
        bc.mc.go(c, bc.BASE + "/#production")
        assert bc.wait_for(c, "visible(q('#pb-tools-toggle'))")
        tap(c, "#pb-tools-toggle")
        tap(c, "#pb-production-cost")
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


def tools_check(c, token, out):
    from desktop_workspace_browser_check import seed
    from operations_browser_check import session
    from topbar_keyboard_browser_check import key

    # 无头标签被系统归到后台时不派发动画帧。键盘和断点检查使用前台标签。
    c.cmd("Page.bringToFront")
    c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
    pid, eid, shots = seed(token)
    other = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "下一集"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    toggle = "#pb-tools-toggle"
    ready = """qa('[data-cut-frame]').length===6 && q('.take-photo img')?.naturalWidth>0 &&
        !q('.pt-filters [role=status]').innerText.includes('正在')"""
    collapsed = """visible(q('#pb-tools-toggle[aria-expanded=false][aria-controls=pb-tools]')) &&
        q('#pb-tools').hidden && !visible(q('#pb-refine'))"""
    tools = ["#pb-refine", "#pb-pipeline", "#pb-agent-audit", "[data-director]",
             "#pb-keyframe-board", "#pb-production-cost", "#pb-issue-work"]

    def wait(expr):
        assert bc.wait_for(c, expr, 8) is True, (expr, c.eval("[location.hash,__errs]"))

    def resize(w, h):
        bc.viewport(c, w, h)
        settle(c)

    for theme in ("day", "night"):
        resize(320, 568)
        c.cmd("Page.addScriptToEvaluateOnNewDocument", source=f"localStorage.setItem('fv.theme','{theme}')")
        bc.mc.go(c, bc.BASE + "/#production")
        wait(ready)
        assert c.eval("document.documentElement.dataset.theme") == theme
        for w, h in [(320, 568), (375, 667), (360, 740), (390, 844),
                     (568, 320), (667, 375), (844, 390), (915, 412)]:
            resize(w, h)
            assert c.eval(collapsed) is True, "手机工具默认收起"
            box = c.eval("""(() => {
                const action=q('[data-plan-start]'), r=action.getBoundingClientRect();
                const pick=q('#pb-episode');
                return [Math.round(r.bottom), r.top>=q('.topbar').getBoundingClientRect().bottom &&
                    r.bottom<=innerHeight && r.left>=0 && r.right<=innerWidth && r.height>=44 &&
                    [action, q('#pb-tools-toggle'), q('[data-plan-refresh]'), ...qa('[data-plan-filter]')].every(centerHit) &&
                    centerHit(pick.closest('.fv-pick')?.querySelector('button') || pick) &&
                    document.documentElement.scrollWidth<=innerWidth];
            })()""")
            print("推荐按钮底边", theme, w, h, box, flush=True)
            assert box[1] is True, "手机推荐操作完整可点"
            bc.capture(c, out, f"tools-{theme}-{w}", delay=0)

        resize(320, 568)
        tap(c, toggle)
        assert c.eval(f"""{json.dumps(tools)}.every(s=>qa(s).length===1 && q('#pb-tools').contains(q(s)) &&
            centerHit(q(s)) && q(s).getBoundingClientRect().height>=44 && q(s).scrollWidth<=q(s).clientWidth+1)
            && q('#pb-tools-toggle').ariaExpanded==='true'""") is True, "七个工具均可触达"
        bc.capture(c, out, f"tools-{theme}-open", delay=0)
        tap(c, toggle)
        assert c.eval(collapsed) is True
        assert not c.eval("window.__errs")

    c.eval("q('#pb-tools-toggle').focus()")
    key(c, "Enter")
    key(c, "Tab")
    wait("document.activeElement===q('#pb-refine')")
    key(c, "Escape")
    wait(collapsed + " && document.activeElement===q('#pb-tools-toggle')")
    key(c, "Space")
    wait("visible(q('[data-director]'))")
    c.eval("window.buttons=qa('#pb-tools button');q('[data-director]').focus()")
    for w, h in [(768, 1024), (1440, 900)]:
        resize(w, h)
        assert c.eval("""!visible(q('#pb-tools-toggle')) && buttons.every(visible) &&
            buttons.slice(0,4).every(b=>b.closest('.episode-head .right')) &&
            buttons.slice(4).every(b=>b.closest('#pb-tools')) &&
            document.activeElement===q('[data-director]')""") is True, "宽屏还原工具和焦点"
    c.eval("q('#pb-production-cost').focus()")
    key(c, "Enter")
    wait("visible(q('#pcost-close'))")
    resize(390, 844)
    key(c, "Escape")
    wait("buttons.every(centerHit) && document.activeElement===q('#pb-production-cost')")
    for button, title, close in [
        ("[data-director]", ".r4-board h2", ".r4-board header button"),
        ("#pb-keyframe-board", "#kb-title", "#kb-close"),
        ("#pb-production-cost", "#pcost-title", "#pcost-close"),
        ("#pb-issue-work", "#iw-title", "[data-iw-close]"),
    ]:
        tap(c, button)
        wait(f"q('{title}')?.textContent.includes('第 1 集')")
        c.eval(f"q('{close}').click()")
        wait(f"!q('{title}')")
    tap(c, toggle)
    tap(c, "[data-plan-filter=action]")
    sid, job = shots[1]
    tap(c, f'[data-cut-frame="{sid}"]')
    tap(c, toggle)
    tap(c, toggle)
    assert c.eval(f"""q('[data-plan-filter=action]').ariaPressed==='true' &&
        q('[data-plan-start]').dataset.plan===q('[data-task-shot="{sid}"]').dataset.plan""") is True
    tap(c, "[data-plan-start]")
    wait(f"+q('#sw-review-target')?.dataset.reviewJob==={job} && visible(q('#sw-back'))")
    c.eval("q('#sw-back').click()")
    wait(ready + " && " + collapsed)
    tap(c, toggle)
    # 挂起真实选集写回，确认旧集仍可见并且实际点中了旧按钮，再验证没有弹出旧账。
    c.eval("""(async()=>{
        const {api}=await import('/js/api.js'), write=api.setContext;
        window.oldCost=q('#pb-production-cost');
        api.setContext=(...args)=>new Promise(resolve=>{
            window.finishWrite=()=>{api.setContext=write;resolve(write(...args))};
        });
    })()""")
    c.eval(f"q('#pb-episode').value='{other}';q('#pb-episode').dispatchEvent(new Event('change'))")
    wait("!!window.finishWrite && oldCost===q('#pb-production-cost')")
    tap(c, "#pb-production-cost")
    settle(c)
    assert c.eval("!q('.pcost-dialog') && oldCost.isConnected") is True, "切集期间禁开旧成本"
    c.eval("finishWrite()")
    wait(collapsed + f" && +q('#pb-production-cost')?.dataset.episode==={other} && !q('[data-cut-frame]')")
    tap(c, toggle)
    tap(c, "#pb-production-cost")
    wait("q('#pcost-title')?.textContent.includes('第 2 集')")
    c.eval("q('#pcost-close').click()")
    assert not c.eval("window.__errs")

    # 未指定分集时，服务端回退首集，不能要求顶栏已写入该集才能使用工具。
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
    bc.mc.go(c, bc.BASE + "/#production")
    wait(collapsed + f" && +q('#pb-episode').value==={eid} && +q('#pb-production-cost').dataset.episode==={eid}")
    assert c.eval("import('/js/store.js').then(m=>m.store.currentEpisodeId===null)") is True
    tap(c, toggle)
    tap(c, "#pb-production-cost")
    assert bc.wait_for(c, "q('#pcost-title')?.textContent.includes('第 1 集')") is True, "未选集仍能打开首集成本"
    c.eval("q('#pcost-close').click()")
    assert not c.eval("window.__errs")

    # 真实受限账号重新进入，不能把管理员上次打开的工具带过来。
    member = session("tools.reader", "viewer")
    user = bc.api("/api/auth/me", member)["user"]["id"]
    role = next(r for r in bc.api("/api/roles", token) if r["code"] == "viewer")
    bc.api(f"/api/roles/{role['id']}/permissions", token, "PUT", {"permissions": ["project:read", "doc:read"]})
    project = bc.api("/api/projects", token, "POST", {"name": "只读项目", "member_ids": [user]})["id"]
    episode = bc.api(f"/api/projects/{project}/episodes", token, "POST", {"title": "只读集"})["id"]
    bc.api("/api/context", member, "PUT", {"project_id": project, "episode_id": episode})
    c.cmd("Network.setCookie", name="fv_session", value=member, url=bc.BASE, path="/", httpOnly=True)
    bc.mc.go(c, bc.BASE + "/#production")
    wait(collapsed + f" && +q('#pb-episode').value==={episode}")
    tap(c, toggle)
    assert c.eval("""qa('#pb-tools button').length===2 && centerHit(q('#pb-refine')) &&
        centerHit(q('[data-director]')) && !q('#pb-keyframe-board,#pb-agent-audit,#pb-pipeline') &&
        !q('#pb-production-cost,#pb-issue-work')""") is True, "只读账号工具范围"
    assert not c.eval("window.__errs")
    print("制作工具双主题、横竖屏、跨断点、键盘、返回、切集和受限账号通过", flush=True)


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
                    [{"js/production-cost.js": receipt_check, "css/cut-board.css": tools_check,
                      "js/production-tools.js": tools_check, "js/studio/director.js": tools_check}.get(path, shot_check)],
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
        run(None, args.screenshots, [shot_check, receipt_check, tools_check])
