"""画风词缀全链路。隔离项目和浏览器，模型清单为固定数据，禁止提交生成。"""

import argparse
import os
from contextlib import closing, nullcontext
from pathlib import Path

import generation_touch_browser_check as gen
import production_browser_check as bc

JS = "js/views/generate-affixes.js"
KN = "js/views/knowledge.js"
MUTATIONS = {
    "phrase": (
        JS,
        "if (add) return raw;",
        "if (add) return raw + ', ' + text;",
        "默认重复点击不叠加",
    ),
    "negative": (
        JS,
        "button.disabled = !available;",
        "button.disabled = false;",
        "无负向参数不虚报生效",
    ),
    "limit": (JS, "positive.length > prompt.maxLength", "false", "超限不写任一提示框"),
    "order": (
        KN,
        "sort_order: affixes.find(a => a.id === editingAffix)?.sort_order ?? 0,",
        "sort_order: 0,",
        "编辑保留原排序",
    ),
    "filter": (
        "js/workspace/affix-library.js",
        "terms[i].includes(term)",
        "true",
        "筛选区分同类正负向",
    ),
    "conflict": (
        KN,
        "siblings.forEach(el => { el.disabled = true; });",
        "",
        "同条处理互斥",
    ),
    "default": (
        KN,
        "if (id === editingAffix) return focusDefault();",
        "",
        "编辑中从卡片定位默认框且不写入",
    ),
    "writing": (
        KN,
        "controls.forEach(el => { el.disabled = true; });",
        "",
        "切换默认中表单不能抢写",
    ),
    "reopen": (
        "js/workspace/evidence.js",
        '[data-issue-resolve]:not([data-issue-resolve$=":reopen"])',
        "[data-issue-resolve]",
        "旧证据仍可重新打开审阅",
    ),
}


def check(c, token, baseline, shots):
    gen.seed(c, token)
    pid = bc.api("/api/projects", token)[0]["id"]
    path = f"/api/projects/{pid}/knowledge/affixes"

    def add(name, cat, pos, neg, order):
        return bc.api(
            path,
            token,
            "POST",
            {
                "name": name,
                "category": cat,
                "positive": pos,
                "negative": neg,
                "is_default": True,
                "sort_order": order,
            },
        )["id"]

    both = add("暮色逆光", "lighting", "金色轮廓光，薄雾", "噪点, 过曝", 7)
    neg = add("校正噪点", "quality", "", "色带", 9)
    js = c.eval

    def wait(s):
        assert bc.wait_for(c, f"Boolean({s})", timeout=9) is True, (
            s,
            js("[window.__errs,document.body.innerText.slice(-260)]"),
        )

    def test(name, s):
        assert js(s), name
        print("通过", name)

    def snap(name):
        bc.capture(c, shots, ("原版" if baseline else "新版") + "-" + name)

    bc.viewport(c, 1280, 800)
    c.cmd("Page.navigate", url=bc.BASE + "/?theme=day#generate")
    wait("window.q && visible(q('#gen-new')) && qa('#gen-rows [data-job]').length===12")
    if not baseline:
        js("""window.realRequest=window.fetch;window.fetch=(i,o)=>String(i.url||i).endsWith('/knowledge/affixes')
            ? Promise.resolve(Response.json({},{status:503})) : realRequest(i,o)""")
    js("q('#gen-new').click()")
    if not baseline:
        wait("q('#jm-affix-bar')?.innerText.includes('未能读取')")
        js("window.fetch=realRequest;q('#jm-affix-bar button').click()")
    wait(
        "visible(q('#jm-params [data-param=negative_prompt]')) && qa('#jm-affix-bar [data-affix-id]').length===2"
    )
    js(f"""window.pos=q('#jm-prompt');window.neg=q('[data-param=negative_prompt]');
    window.pill=q('[data-affix-id="{both}"]'); window.minus=q('[data-affix-id="{neg}"]');
    window.inject=q('#jm-affix-apply-default');
    setValue('#jm-prompt','远山，  青石桥');setValue('[data-param=negative_prompt]','模糊');
    inject.click();window.first=[pos.value,neg.value];inject.click();
    inject.scrollIntoView({{block:'center'}})""")
    print(
        "连续两次注入",
        js("[first,[pos.value,neg.value],pill.ariaPressed,minus.ariaPressed]"),
    )
    snap("画风注入")
    if baseline:
        js("q('#jm-cancel').click()")
        c.cmd("Page.navigate", url=bc.BASE + "/?theme=day&step=affix#knowledge/0")
        wait("location.search.includes('affix') && window.q && q('[data-affix-card]')")
        snap("词缀库")
        return
    test("默认重复点击不叠加", "pos.value===first[0] && neg.value===first[1]")
    test(
        "保留原句和标点",
        "pos.value.startsWith('远山，  青石桥') && neg.value.startsWith('模糊')",
    )
    test(
        "正负多段与仅负向均生效",
        "pill.ariaPressed==='true'&&minus.ariaPressed==='true'&&pos.value.includes('金色轮廓光，薄雾')&&neg.value.includes('噪点, 过曝')&&neg.value.includes('色带')",
    )
    js("pill.click()")
    test(
        "单项撤销保留另一项",
        "pos.value==='远山，  青石桥'&&neg.value==='模糊, 色带'&&pill.ariaPressed==='false'&&minus.ariaPressed==='true'",
    )
    js("setValue('[data-param=negative_prompt]','模糊')")
    test("手改负向即时重算", "minus.ariaPressed==='false'")
    js(
        "setValue('#jm-prompt','云海，金色轮廓光，远山, 薄雾');setValue('[data-param=negative_prompt]','噪点，过曝')"
    )
    test("不把分散短语当成组合", "pill.ariaPressed==='false'")
    js(
        "setValue('#jm-prompt','山'.repeat(pos.maxLength));setValue('[data-param=negative_prompt]','原文');pill.click()"
    )
    test(
        "超限不写任一提示框",
        """pos.value.length===pos.maxLength && neg.value==='原文'
        && q('[data-affix-note]').textContent.includes('上限')""",
    )
    js("setValue('#jm-prompt','远山');setValue('#jm-mode','cloud')")
    wait("visible(q('#jm-confirm')) && !q('[data-param=negative_prompt]')")
    test(
        "无负向参数不虚报生效",
        "minus.disabled && minus.ariaPressed==='false' && q('[data-affix-note]').textContent.includes('负向')",
    )
    js("q('#jm-confirm').checked=true;inject.click()")
    test(
        "只应用正向并撤销旧费用确认",
        "pill.ariaPressed==='true' && !q('#jm-confirm').checked && pos.value==='远山, 金色轮廓光，薄雾'",
    )
    test("未发作业", "!unexpectedWrites.length && !__errs.length")
    js("q('#jm-cancel').click()")
    c.cmd("Page.navigate", url=bc.BASE + "/?theme=day&step=affix#knowledge/0")
    wait("location.search.includes('affix') && window.q && q('[data-affix-query]')")
    snap("词缀库")
    js("q('[data-affix-defaults]').click();setValue('[data-affix-query]','过曝')")
    test(
        "筛选区分同类正负向",
        f"""qa('[data-affix-card]:not([hidden])').length===1 &&
        visible(q('[data-affix-card="{both}"]')) && q('[data-affix-preview]').textContent.includes('色带')""",
    )
    js("q('[data-cat=quality]').click()")
    test(
        "分类无匹配且可重置",
        "!q('[data-affix-card]:not([hidden])') && q('[data-affix-count]').textContent.includes('没有匹配')",
    )
    js(
        "q('[data-affix-reset]').click();q('[data-cat=lighting]').click();q('[data-affix-defaults]').click()"
    )
    js(f"""q('[data-affix-edit="{both}"]').click()""")
    wait("q('#kn-affix-cancel') && q('#kn-affix-name').value==='暮色逆光'")
    test(
        "重绘保留筛选",
        "q('[data-affix-defaults]').checked && q('[data-cat=lighting]').ariaPressed==='true'",
    )
    js("setValue('#kn-affix-name','海岸暮色');q('#kn-affix-save').click()")
    wait(
        "!q('#kn-affix-cancel') && q('[data-affix-card]:not([hidden])')?.innerText.includes('海岸暮色')"
    )
    assert next(a["sort_order"] for a in bc.api(path, token) if a["id"] == both) == 7, (
        "编辑保留原排序"
    )
    print("通过 编辑保留原排序")
    js("q('[data-affix-reset]').click();q('.kn-affix-total summary').click()")
    for w, h in ((1440, 900), (820, 1180), (390, 844), (320, 568)):
        bc.viewport(c, w, h)
        js("scrollTo(0,0);q('[data-affix-jump]').click()")
        wait("document.activeElement===q('[data-affix-query]') && document.activeElement.getBoundingClientRect().top>=52 && document.activeElement.getBoundingClientRect().bottom<innerHeight")
        test(
            f"{w} 组合检索不横溢",
            "document.documentElement.scrollWidth<=innerWidth+1 && q('.kn-collection').scrollWidth<=q('.kn-collection').clientWidth+1",
        )
        if w == 390:
            snap("手机默认范围")
    bc.viewport(c, 1280, 800)
    js(f"""window.editId={both}; window.otherId={neg};
        window.affixButton=(action,id=editId)=>q('[data-affix-'+action+'="'+id+'"]');
        window.affixWrites=[]; window.affixFetch=window.fetch;
        window.fetch=async(i,o)=>{{
          if((o?.method || i.method)==='PUT' && String(i.url||i).includes('/knowledge/affixes/')){{
            affixWrites.push([Number(String(i.url||i).split('/').at(-1)),JSON.parse(o.body)]);
            if(window.failToggle)return Response.json({{}},{{status:503}});
            if(window.holdAffix)await new Promise(r=>window.resumeAffix=r);
          }}
          return affixFetch(i,o);
        }};
        affixButton('edit').click()""")
    wait("q('#kn-affix-cancel') && q('#kn-affix-name').value==='海岸暮色'")
    js("""setValue('#kn-affix-pos','海风，斜阳');
        affixButton('toggle-default').click()""")
    test(
        "编辑中从卡片定位默认框且不写入",
        """document.activeElement===q('#kn-affix-default') && q('#kn-affix-default').checked
        && !affixWrites.length && q('#kn-affix-pos').value==='海风，斜阳'""",
    )
    js("q('#kn-affix-default').click();affixButton('edit').click()")
    test(
        "同条编辑保持草稿并定位名称",
        """document.activeElement===q('#kn-affix-name') && !q('#kn-affix-default').checked
        && q('#kn-affix-pos').value==='海风，斜阳'""",
    )
    js("window.failToggle=true;affixButton('toggle-default',otherId).click()")
    wait("affixWrites.length===1 && !affixButton('toggle-default',otherId).disabled")
    test(
        "其他词缀切换失败后解锁且保留输入",
        """affixWrites[0][0]===otherId && !q('#kn-affix-save').disabled
        && !q('#kn-affix-default').checked && q('#kn-affix-pos').value==='海风，斜阳'""",
    )
    js("""window.failToggle=false;window.holdAffix=true;
        window.oldForm=q('#kn-affix-form');affixButton('toggle-default',otherId).click()""")
    wait("typeof window.resumeAffix==='function'")
    js("oldForm.requestSubmit()")
    test(
        "切换默认中表单不能抢写",
        """affixWrites.length===2 && q('#kn-affix-save').disabled
        && affixButton('del',otherId).disabled && !q('[data-affix-query]').disabled""",
    )
    js("resumeAffix();window.resumeAffix=null")
    wait("!oldForm.isConnected && q('#kn-affix-cancel')")
    test(
        "其他词缀独立切换成功且保留当前输入",
        """affixWrites[1][0]===otherId && affixButton('toggle-default',otherId).innerText.includes('设为默认')
        && q('#kn-affix-pos').value==='海风，斜阳' && !q('#kn-affix-default').checked""",
    )
    js("window.oldForm=q('#kn-affix-form');q('#kn-affix-save').click()")
    wait("typeof window.resumeAffix==='function'")
    test(
        "词缀保存中禁止重复提交和冲突操作",
        """affixButton('toggle-default').disabled && affixButton('del').disabled
        && q('#kn-affix-save').disabled && q('#kn-affix-cancel').disabled""",
    )
    js("""affixButton('toggle-default').click();oldForm.requestSubmit();
        window.holdAffix=false;resumeAffix()""")
    wait("!oldForm.isConnected && !q('#kn-affix-cancel')")
    saved = {a["id"]: a for a in bc.api(path, token)}
    assert (
        js("affixWrites.length===3 && affixWrites[2][0]===editId && !__errs.length")
        and saved[both]["positive"] == "海风，斜阳"
        and not saved[both]["is_default"]
        and not saved[neg]["is_default"]
    )
    print("通过 两条记录按各自的目标和默认状态入库")
    js("window.fetch=affixFetch")
    part = bc.api(f"/api/projects/{pid}/episodes", token)[0]["id"]
    asset = bc.api(
        f"/api/projects/{pid}/assets",
        token,
        "POST",
        {"kind": "prop", "name": "白瓷灯笼", "summary": "", "scope": "project"},
    )["id"]
    shot = bc.api(
        f"/api/episodes/{part}/shots",
        token,
        "POST",
        {"summary": "点亮白瓷灯笼", "duration": 2},
    )["id"]
    issues = f"/api/projects/{pid}/knowledge/consistency"
    bc.api(issues + "/scan", token, "POST", {})
    rid = next(
        i["id"]
        for i in bc.api(issues, token)
        if i["issue_key"] == f"shot_missing_asset:{shot}:{asset}"
    )
    c.cmd("Page.navigate", url=bc.BASE + "/?theme=night&step=issues#knowledge/1")
    wait(
        f"""location.search.includes('issues') && window.q && q('[data-issue-id="{rid}"]')"""
    )
    js(f"""window.card=q('[data-issue-id="{rid}"]');window.adopt=card.querySelector('[data-issue-resolve$=adopt]');
        window.ignore=card.querySelector('[data-issue-resolve$=ignore]');card.scrollIntoView({{block:'center'}})""")
    test("采纳说明具体资产", f"adopt.textContent.includes('绑定资产 #{asset}')")
    snap("分镜绑定")
    js("""window.sent=[];window.pass=window.fetch;window.offlineCount=0;
       window.fetch=(i,o)=>{if(!String(i.url||i).endsWith('/resolve'))return pass(i,o);
          offlineCount++;return Promise.resolve(Response.json({},{status:503}))};ignore.click()""")
    wait("offlineCount===1 && !ignore.disabled && !adopt.disabled")
    js("""
       window.fetch=async(i,o)=>{if(String(i.url||i).endsWith('/resolve')){
         sent.push(JSON.parse(o.body));await new Promise(r=>window.finish=r)}
         return pass(i,o)};
       adopt.click()""")
    wait("window.finish && adopt.disabled")
    test("同条处理互斥", "ignore.disabled && sent.length===1 && sent[0].expected_token")
    js("ignore.click();finish()")
    wait("!card.isConnected && q('#kn-scan-btn')")
    test("真实写入仅一次", "sent.length===1 && !__errs.length")

    def current_shot():
        return next(
            s for s in bc.api(f"/api/episodes/{part}/shots", token) if s["id"] == shot
        )

    adopted = current_shot()
    assert adopted["asset_ids"] == [asset]
    js("q('[data-kn-filter=adopted]').click()")
    wait(f"""q('[data-issue-id="{rid}"]')?.innerText.includes('已绑定的资产会保留')""")

    def inspect_old_source():
        js(f"""q('[data-proof-for="{rid}"]').click()""")
        wait("q('[data-proof] [role=alert]')?.textContent.includes('旧版证据')")

    pilot = js("!!q('[data-proof]')")
    js(f"""window.reopen=q('[data-issue-resolve="{rid}:reopen"]')""")
    if pilot:
        inspect_old_source()
        test("旧证据仍可重新打开审阅", "!reopen.disabled")
    js("""(async()=>{
        const {store}=await import('/js/store.js');
        const original=store.permissions;
        store.permissions=original.filter(p=>p!=='doc:write');
        try { reopen.click(); } finally { store.permissions=original; }
    })()""")
    test("撤销编辑权限后不能重开", "sent.length===1 && !reopen.disabled")
    js("window.finish=null;reopen.click()")
    wait("window.finish && reopen.disabled")
    if pilot:
        inspect_old_source()
    js("reopen.click()")
    test("证据更新不解锁在途操作", "reopen.disabled && sent.length===2")
    js("window.fetch=pass;finish()")
    wait(
        f"""!q('[data-issue-id="{rid}"]') && q('[data-kn-filter=adopted]')?.ariaPressed==='true'"""
    )
    assert (
        current_shot() == adopted
        and next(i["status"] for i in bc.api(issues, token) if i["id"] == rid) == "open"
    )
    print("通过 重新打开保留资产关联")
    js("q('[data-kn-filter=open]').click()")
    wait(f"""q('[data-issue-resolve="{rid}:adopt"]')""")
    if pilot:
        inspect_old_source()
    js(f"""window.repeatStatuses=[];
        window.fetch=async(i,o)=>{{
          const r=await pass(i,o);
          if(String(i.url||i).endsWith('/{rid}/resolve'))repeatStatuses.push(r.status);
          return r;
        }};
        window.repeat=q('[data-issue-resolve="{rid}:adopt"]');repeat.click()""")
    if pilot:
        test(
            "旧证据仍拦截再次采纳与忽略",
            f"""repeat.disabled && q('[data-issue-resolve="{rid}:ignore"]').disabled
            && !repeatStatuses.length && !__errs.length""",
        )
        js(f"""window.fetch=(i,o)=>String(i.url||i).endsWith('/shots/{shot}/workbench')
            ? Promise.resolve(Response.json({{}},{{status:503}})) : pass(i,o);
            q('[data-proof-for="{rid}"]').click()""")
        wait("q('[data-proof]').innerText.includes('服务暂时不可用，请稍后重试')")
        test(
            "证据读取失败不解禁旧证据",
            f"""repeat.disabled && q('[data-issue-resolve="{rid}:ignore"]').disabled""",
        )
    else:
        wait("repeatStatuses.length && !repeat.disabled")
        test(
            "再次采纳过期证据时提示重扫",
            """repeatStatuses.join()==='409' && document.body.innerText.includes('重新扫描后核对')
            && repeat.isConnected && !__errs.length""",
        )
    assert current_shot() == adopted and adopted["revision"] > 0
    js("window.fetch=pass;q('#kn-scan-btn').click()")
    wait("!repeat.isConnected && q('#kn-scan-btn')")
    assert current_shot() == adopted and all(i["id"] != rid for i in bc.api(issues, token))
    print("通过 重扫清除已修复项，镜头版本和资产引用未重复写入")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--mutation", choices=MUTATIONS)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("请启用断言")
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0",
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(args.pilot or args.mutation == "reopen")),
    )
    patch = (
        bc.mutated_frontend(*MUTATIONS[args.mutation][:3])
        if args.mutation
        else nullcontext(args.baseline)
    )
    with (
        patch as frontend,
        bc.isolated_browser(bc.FORM_RECORDER + gen.RECORDER, frontend=frontend) as (
            c,
            token,
        ),
        closing(c.s),
    ):
        try:
            check(c, token, bool(args.baseline), args.screenshots)
        except AssertionError as err:
            if not args.mutation or str(err) != MUTATIONS[args.mutation][3]:
                raise
            print("精确拦截", err)
        else:
            assert not args.mutation, "未拦住变异"
