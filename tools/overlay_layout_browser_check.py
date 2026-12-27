"""在临时库验证短屏弹窗、抽屉与行菜单。键盘只回放可见区，不替代实体设备。"""

import argparse
import json
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc
import shot_desk_browser_check as desk

MUTATIONS = {
    "form": (
        "js/views/workbench-settings.js",
        'class="modal ui-dialog ui-form" id="sw-modal"',
        'class="modal" id="sw-modal"',
        "设定边界",
    ),
    "menu": (
        "js/row-menu.js",
        "!menu.contains(e.target)) close(true)",
        "true) close(true)",
        "菜单内部滚动",
    ),
    "drawer": (
        "js/util.js",
        "activeDrawer?.contains(e.target) && trapTab(activeDrawer, e.shiftKey)",
        "false",
        "抽屉焦点",
    ),
    "keyboard": (
        "js/app.js",
        "followOverlayArea();",
        "/* no visual viewport */",
        "键盘避让",
    ),
    "source": (
        "css/script-source.css",
        "scroll-margin-block-start:8px;",
        "scroll-margin-block-start:68px;",
        "对照栏定位",
    ),
}

PROBE = (
    bc.FORM_RECORDER
    + """
window.frame = () => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))));
window.settled = async el => {
 await document.fonts.ready; await frame();
 await Promise.allSettled(el.getAnimations({subtree:true}).filter(a=>{
   const t=a.effect.getTiming(); return t.iterations===1 && t.duration<500;
 }).map(a=>a.finished));return frame();
};
window.within = (el,clip) => {
 const r=el.getBoundingClientRect(), v=visualViewport,b=clip?.getBoundingClientRect();
 return r.height>0 && r.width>0 && r.left>=-1 && r.right<=innerWidth+1 &&
 r.top>=Math.max(v.offsetTop,b?.top??0)-1 && r.bottom<=Math.min(v.height+v.offsetTop,b?.bottom??innerHeight)+1;
};
window.hit = el => {
 const r=el.getBoundingClientRect();
 return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
};
window.area = (height,offsetTop) => {
 for (const [k,value] of Object.entries({height,offsetTop})) {
   if(height) Object.defineProperty(visualViewport,k,{value,configurable:true});
   else delete visualViewport[k];
 }
 visualViewport.dispatchEvent(new Event('resize')); return frame();
};
window.show = async sel => {
 const b=q(sel);
 for(let p=b.parentElement;p;p=p.parentElement) if(p.tagName==='DETAILS')p.open=true;
 b.scrollIntoView({block:'center',behavior:'instant'});await frame();
 b.focus({preventScroll:true}); b.click();return frame();
};
"""
)


def key(c, name, shift=False):
    code = {"Escape": 27, "End": 35, "Home": 36, "Tab": 9}[name]
    for event in ("keyDown", "keyUp"):
        c.cmd(
            "Input.dispatchKeyEvent",
            type=event,
            key=name,
            code=name,
            windowsVirtualKeyCode=code,
            # CDP 的 1 是 Alt，8 才是 Shift。反向 Tab 必须真的从首项回到末项。
            modifiers=8 if shift else 0,
        )
    c.eval("frame()")


def seed_details(token, jid):
    from repositories.content import assets
    from repositories.jobs import jobs

    job = jobs.get(jid)
    pid = job["project_id"]
    for kind in ("novel", "script"):
        bc.api(
            f"/api/projects/{pid}/documents",
            token,
            "POST",
            {
                "kind": kind,
                "episode_id": job["episode_id"],
                "title": "长稿对照",
                "content": "一日春光。\n" * 100,
            },
        )
    aid = assets.create(pid, "prop", "验收道具", "", "一张纸")["id"]
    row = jobs.create(
        {
            "project_id": pid,
            "kind": "image",
            "capability": "image",
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "test",
            "adapter_version": "mock",
            "prompt_snapshot": "抽屉展示与滚动测试",
            "params": {},
            "input_refs": ["op:asset_image", f"asset:{aid}"],
            "created_by": bc.mc._admin_id(),
        }
    )
    assert jobs.claim_next("overlay", 60)["id"] == row["id"]
    jobs.fail(row["id"], "overlay", "test", "仅用于验证失败详情排版")
    return aid


def run(c, sid, aid, theme):
    js = c.eval

    def wait(condition):
        assert bc.wait_for(c, condition, 10), condition

    def go(page, **options):
        assert js(f"""(async()=>{{const {{renderView}}=await import('/js/router.js');
          return await renderView('{page}',{json.dumps(options)})}})()""")
        js("frame()")

    c.cmd("Emulation.setTouchEmulationEnabled", enabled=True)
    bc.viewport(c, 568, 320)
    guard = c.cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        source=f"localStorage.setItem('fv.theme','{theme}')",
    )
    c.cmd("Page.navigate", url=bc.BASE + f"/?overlay={theme}#production")
    wait(
        f"location.search==='?overlay={theme}' && !!window.q && !!q('#pb-episode') && document.documentElement.dataset.theme==='{theme}'"
    )
    c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=guard["identifier"])
    go("shot", param=str(sid))
    js("""show('#sw-edit')""")
    js("""settled(q('#sw-modal'))""")
    assert js("""within(q('#sw-modal .modal-box')) && hit(q('#sw-save')) &&
      within(q('#sw-modal .modal-head')) && q('#sw-modal .modal-body').clientHeight>90"""), (
        "设定边界"
    )
    js("""window.bodyBox=q('#sw-modal .modal-body');window.baseY=scrollY;
      bodyBox.scrollTop=bodyBox.scrollHeight;frame()""")
    assert js(
        """bodyBox.scrollTop>0 && hit(q('#sw-trim-out')) && hit(q('#sw-save')) && scrollY===baseY"""
    ), "设定末项"
    bc.viewport(c, 390, 844)
    js("""frame()""")
    js("""q('#sw-trim-out').focus({preventScroll:true});area(318,61)""")
    assert js("""within(q('#sw-modal .modal-box')) && within(q('#sw-trim-out'),bodyBox)
      && hit(q('#sw-trim-out')) && hit(q('#sw-save'))"""), "键盘避让"
    js("bodyBox.scrollTop=0;area(330,53)")
    assert js("bodyBox.scrollTop===0"), "手动滚动回跳"
    js("area(205,45)")
    js("q('#sw-save').scrollIntoView({block:'nearest',behavior:'instant'});frame()")
    assert js("within(q('#sw-save')) && hit(q('#sw-save'))"), "超短屏保存"
    key(c, "Escape")
    wait("q('#sw-modal').hidden")
    js("area(0,0)")
    bc.viewport(c, 320, 690)
    js("frame()")
    js("show('#bell-btn')")
    js("settled(q('#bell-menu'))")
    assert js("within(q('#bell-menu'))"), "通知边界"
    key(c, "Escape")
    bc.viewport(c, 568, 320)
    go("projects")
    js("""show('[data-more]')""")
    js("""window.menu=q('#row-menu'); settled(menu)""")
    assert js("""within(menu) && menu.scrollHeight>menu.clientHeight"""), "长菜单样本"
    js("menu.scrollTop=menu.scrollHeight;frame()")
    assert js("""!menu.hidden && menu.scrollTop>0"""), "菜单内部滚动"
    for name, pos in [("End", -1), ("Home", 0)]:
        key(c, name)
        assert js(f"""document.activeElement===qa('#row-menu [role=menuitem]:enabled').at({pos})
          && within(document.activeElement,menu) && hit(document.activeElement)"""), (
            name
        )
    key(c, "Escape")
    assert js("menu.hidden && document.activeElement===q('[data-more]')"), "菜单返回"
    go("models")
    js("show('.ml-center .help-tip.lg')")
    js("window.tip=q('.help-tip.is-open .tip-pop');settled(tip)")
    assert js("within(tip) && hit(tip) && tip.scrollHeight>tip.clientHeight"), (
        "帮助内容"
    )
    js("tip.scrollTop=tip.scrollHeight;frame()")
    assert js("tip.scrollTop>0 && hit(tip)"), "帮助滚动"
    key(c, "Escape")
    assert js("!visible(tip)"), "帮助退出"
    js("dispatchEvent(new Event('app:command'));frame()")
    js("settled(q('#palette'))")
    js("area(205,57)")
    assert js(
        """within(q('.pal-box')) && hit(q('#palette-input')) && q('#palette-list').clientHeight>50"""
    ), "跳转键盘"
    key(c, "Escape")
    js("area(0,0)")
    go("writing", sub=1)
    js("show('#doc-ref-toggle')")
    js("settled(q('#ref-drawer-panel'))")
    assert js("within(q('#ref-drawer-panel')) && hit(q('#ref-drawer-close'))"), (
        "对照栏定位"
    )
    js("q('#ref-drawer-close').click();frame()")
    assert js("document.activeElement===q('#doc-ref-toggle')"), "对照栏返回"
    go("generate")
    wait("!!q('#gen-rows [data-open]')")
    js("window.entry=q('#gen-rows [data-open]');show('#gen-rows [data-open]')")
    wait("!!q('#gen-drawer-body .kv-grid')")
    js("window.panel=q('#gen-drawer');settled(panel)")
    assert js("""within(panel.querySelector('.drawer-panel')) && !!q('#module-menu').closest('[inert]')
        && getComputedStyle(document.documentElement).overflowY==='hidden'"""), (
        "抽屉边界与背景"
    )
    # Chromium 在没有其他可聚焦元素时可能自行循环。插入可关闭的通知，
    # 验证焦点依然只在抽屉首尾移动，不会被页面播报区域接走。
    js("""window.notice=document.createElement('div');notice.className='toast-host';
      notice.innerHTML='<button type="button">关闭通知</button>'; document.body.prepend(notice);
      window.first=q('#gen-drawer-close');first.focus();
      window.last=[...panel.querySelectorAll('a[href],button:enabled,input:enabled,textarea:enabled,select:enabled,[tabindex="0"]')]
        .filter(e=>e.offsetParent!==null).at(-1)""")
    key(c, "Tab", True)
    assert js("document.activeElement===last && panel.contains(last)"), "抽屉焦点"
    key(c, "Tab")
    assert js("document.activeElement===first"), "抽屉焦点"
    js("notice.remove()")
    js(
        "window.inside=q('#gen-drawer-body');inside.scrollTop=inside.scrollHeight;frame()"
    )
    assert js(
        "inside.scrollTop>0 && inside.scrollTop+inside.clientHeight>=inside.scrollHeight-1 && hit(q('#gen-drawer-close'))"
    ), "抽屉末项"
    key(c, "Escape")
    wait("panel.hidden")
    assert js(
        "!q('#module-menu').closest('[inert]') && document.activeElement===entry"
    ), "抽屉返回"
    go("assets", param=aid, sub=0)
    js("q('[data-ad-tab=usage]')?.click();frame()")
    wait("visible(q('[data-ad-job-open]'))")
    js("show('[data-ad-job-open]')")
    wait("!!q('#ad-job-drawer-body .drawer-actions')")
    js("settled(q('#ad-job-drawer'))")
    assert js("""within(q('#ad-job-drawer .drawer-panel')) && hit(q('#ad-job-drawer-close'))
      && !!q('#module-menu').closest('[inert]')"""), "资产抽屉"
    key(c, "Escape")
    assert js(
        "q('#ad-job-drawer').hidden && document.activeElement===q('[data-ad-job-open]')"
    ), "资产抽屉返回"
    assert not js("window.__errs?.length"), js("window.__errs")
    print(
        "通过",
        theme,
        "短屏设定、键盘平移、通知、长菜单、帮助、跳转、稿件对照、生成与资产抽屉、焦点返回",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutation", choices=MUTATIONS)
    group.add_argument("--frontend", type=Path)
    args = parser.parse_args()
    mutation = MUTATIONS.get(args.mutation)
    patch = (
        bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(args.frontend)
    )
    with (
        patch as frontend,
        bc.isolated_browser(PROBE, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        sid, jid = desk.seed(token)[0]
        aid = seed_details(token, jid)
        try:
            for theme in ("night", "day"):
                run(c, sid, aid, theme)
        except AssertionError as exc:
            if not mutation or str(exc) != mutation[3]:
                raise
            print("按预期拦截", exc)
        else:
            assert not mutation, "未拦截变异"


if __name__ == "__main__":
    main()
