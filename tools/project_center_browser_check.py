"""项目中心隔离验收。仅用临时库和模拟历史，无真实生成、云端或外发操作。"""

import argparse
import json
import os
import secrets
from contextlib import closing, nullcontext
from pathlib import Path

import library_touch_browser_check as screen
import module_map_browser_check as home
import production_browser_check as bc

RECORDER = (
    bc.FORM_RECORDER
    + """
window.calls=[];
window.field=(sel,v)=>{const input=q(sel);input.value=v;input.dispatchEvent(new Event('input',{bubbles:true}));};
const native=window.fetch;
window.fetch=async(input,init={})=>{
 const url=new URL(input.url||input,location.href),path=url.pathname,method=init.method||'GET';
 calls.push([path,method,url.search]);
 const key=method+' '+path;
 if(window.fail===key) return Response.json({detail:'隔离测试暂不可用'},{status:503});
 const held=window.hold===key;
 if(held) window.hold=null;
 const response=await native(input,init);
 if(held){
    const data=await response.json();
    await new Promise(r=>window.resume=r);
    return Response.json(data);
 }
 if(window.longProject && path==='/api/projects' && method==='GET') {
    const rows=await response.json(), project=rows.find(p=>p.id===window.longProject);
    project.name='A'.repeat(60);
    project.description='未分词'.repeat(140);
    project.tags=['x'.repeat(20),'样'.repeat(20),'第三个标签'];
    project.costs=[{currency:'USD',total_micros:3560000,pending:2}];
    return Response.json(rows);
 }
 if(window.omit && path==='/api/project-cards')
   return Response.json((await response.json()).filter(row=>row.project_id!==window.omit));
 return response;
};
"""
)


def seed(token):
    from db import get_conn
    from repositories.projects import projects

    data = home.seed(token)
    for key, text, tags in [
        ("pid", "暮色中的灯塔亮起，领航员收到了一封来自海底的信。", ["主线", "海岸", "短剧"]),
        ("foreign", "一段关于成长和告别的夜行旅程。", ["短剧", "奇幻"]),
        ("signed", "FoamStudio 联合制作", ["海岸", "交付"]),
        ("recovered", "", ["奇幻", "番外"]),
        ("archived", "等待复排的旧版本", ["历史"]),
    ]:
        projects.set_tags(data[key], tags)
        with get_conn() as conn:
            conn.execute("UPDATE project SET description=? WHERE id=?", (text, data[key]))
    for i, name in enumerate(["林川", "乔安", "乔安"]):
        data[f"uid{i}"] = bc.api(
            "/api/users",
            token,
            "POST",
            dict(
                username=f"studio{i}",
                display_name=name,
                password=secrets.token_urlsafe(22) + "Aa2!",
                roles=["editor"],
            ),
        )["id"]
    bc.api(f"/api/projects/{data['pid']}/members", token, "POST", dict(user_id=data["uid0"]))
    return data


def start(c, data):
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + "/?center=check#projects")
    assert bc.wait_for(c, "!!window.q && qa('.pc-delivery').length===4", 12) is True, c.eval(
        "[window.__errs,document.body.innerText.slice(0,460)]"
    )
    c.eval(
        """(async()=>{window.st=(await import('/js/store.js')).store;window.route=(await import('/js/router.js')).renderView;})()"""
    )
    assert c.eval("st.currentEpisodeId") == data["episode"]


def shots(c, folder, label, data):
    for w, h, theme in [
        (1440, 900, "day"),
        (1280, 800, "day"),
        (2560, 1440, "night"),
        (820, 1180, "day"),
        (390, 844, "night"),
    ]:
        screen.size(c, w, h, theme)
        c.eval("window.scrollTo(0,0)")
        bc.capture(c, folder, f"{label}-{w}", 220)
        print(
            w,
            c.eval("""({横溢:document.documentElement.scrollWidth-innerWidth,
        卡片:qa('tr[data-id]:not([hidden])').length,首卡底边:Math.round(q('tr.sel').getBoundingClientRect().bottom),
        摘要请求:calls.filter(([p])=>p==='/api/project-cards').length,错误:window.__errs})"""),
        )
    screen.size(c, 1440, 900)
    for name, op in [
        ("清单", "q('[data-list]').click()"),
        ("新建", "q('#btn-new-project').click()"),
        (
            "成员",
            f"""q('#np-cancel').click();q('[data-more="{data["pid"]}"]').click();
                    q('#row-menu [data-act=members]').click()""",
        ),
    ]:
        c.eval(op)
        if name == "新建":
            assert bc.wait_for(c, "qa('[data-np-member]').length===3") is True
        if name == "成员":
            assert bc.wait_for(c, "visible(q('#mem-add-btn'))") is True
        bc.capture(c, folder, f"{label}-{name}")
    c.eval("q('#mem-close').click();q('[data-grid]').click();window.scrollTo(0,0)")


def before(c, data):
    c.eval("field('#proj-search','foamstudio')")
    print("英文介绍匹配", c.eval("qa('#proj-rows tr:not([hidden])').length"))
    c.eval("field('#proj-search','');window.calls=[];q('#proj-rows tr.sel').click()")
    c.eval("new Promise(r=>setTimeout(r,900))")
    print(
        "重复点当前行",
        data["episode"],
        c.eval(
            "({当前集:st.currentEpisodeId,请求:calls.filter(([p])=>['/api/context','/api/projects','/api/project-cards'].includes(p))})"
        ),
    )
    c.eval(
        """field('#proj-search','萤火');q('#btn-new-project').click();field('#np-name','新建样例');q('#np-create').click()"""
    )
    assert bc.wait_for(c, "qa('#proj-rows tr').length===6", 10) is True
    c.eval("new Promise(r=>setTimeout(r,700))")
    print(
        "旧筛选下新项目",
        c.eval(
            "({可见:visible(q('tr.sel')),结果:q('#proj-msg').innerText,条件:q('#proj-search').value})"
        ),
    )


def inspect(c, token, data, folder):
    pid, foreign, signed = data["pid"], data["foreign"], data["signed"]
    js = c.eval

    def test(label, expression, timeout=6):
        if bc.wait_for(c, f"Boolean({expression})", timeout) is not True:
            raise AssertionError(
                label,
                js("""[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,550),
                document.activeElement?.outerHTML.slice(0,130),q('.toast')?.textContent,
                q('#mem-list')?.innerText,window.calls.slice(-7),window.bounds?.()]"""),
            )
        print("通过", label, flush=True)

    def click(selector):
        s = json.dumps(selector)
        assert bc.wait_for(c, f"visible(q({s}))") is True, (
            selector,
            js("[location.hash,document.body.innerText.slice(0,620)]"),
        )
        js(f"q({s}).click()")

    def row(project):
        return f'#proj-rows tr[data-id="{project}"]'

    def go():
        js("route('projects',{})")
        test("项目库完成读取", "visible(q('#pc-phase')) && !!q('.pc-stage')")

    def context(project, episode=None):
        saved = bc.api("/api/context", token)
        assert saved["project_id"] == project and saved.get("episode_id") == episode, saved

    js("""window.phase=value=>{q('#pc-phase').value=value;q('#pc-phase').dispatchEvent(new Event('change',{bubbles:true}));};
      window.shown=()=>qa('#proj-rows tr:not([hidden])').map(x=>+x.dataset.id).sort((a,b)=>a-b).join(',');
      window.writes=(method,path)=>calls.filter(([p,m])=>p===path&&m===method).length;
      window.bounds=()=>[document.documentElement.scrollWidth-innerWidth,
       ...qa('.pc-directory .table-wrap,.pc-directory .card-head,#proj-rows tr:not([hidden]),.modal:not([hidden]) .modal-body')
       .map(el=>el.scrollWidth-el.clientWidth)];
      window.calls=[];q('#proj-rows tr.sel').click()""")
    js("new Promise(r=>setTimeout(r,750))")
    test(
        "重选保留当前集且零请求",
        f"""st.currentEpisodeId==={data["episode"]}&&
      !calls.some(([p])=>['/api/context','/api/projects','/api/project-cards'].includes(p))""",
    )
    context(pid, data["episode"])
    click("#proj-pick")
    test("顶栏只列在产项目", "qa('#proj-menu .pm-item').length===4")
    click("#proj-menu [aria-selected=true]")
    js("new Promise(r=>setTimeout(r,400))")
    test(
        "顶栏重选也保留当前集",
        f"st.currentEpisodeId==={data['episode']} && !writes('PUT','/api/context')",
    )
    context(pid, data["episode"])
    js("field('#proj-search','ＦＯＡＭstudio   海岸')")
    test("宽窄字符与英文介绍", f"shown()==='{signed}'")
    js(f"""field('#proj-search','#{pid} 主线');q('[data-pick="{pid}"]').click()""")
    test("准确编号与标签交集", f"shown()==='{pid}'&&!q('#batch-bar').hidden")
    js("field('#proj-search','萤火')")
    test(
        "剔除隐藏勾选",
        f"shown()==='{foreign}' && !q('[data-pick=\"{pid}\"]').checked && q('#batch-bar').hidden",
    )
    click("[data-pc-locate]")
    test("定位当前项目", "visible(q('tr.sel'))&&q('[data-pc-back]')")
    click("[data-pc-back]")
    test("返回先前搜索", f"shown()==='{foreign}'&&q('#proj-search').value==='萤火'")
    js("field('#proj-search','');phase('partial')")
    test(
        "部分交付与制作阶段分离",
        f"""shown()==='{signed}'&& q('{row(signed)} .pc-delivery').innerText.includes('2 / 3 集')""",
    )
    click("#pc-filter")
    test("进度与异常可组合", "shown()===''&&visible(q('#proj-clear'))")
    click("#proj-clear")
    click("[data-status=active]")
    click("[data-tag=海岸]")
    test("双项目标签", f"shown()==='{','.join(map(str, sorted([pid, signed])))}'")
    click("[data-tag=海岸]")
    test("检索不额外拉取摘要", "!calls.some(([p])=>p==='/api/project-cards')")
    js(f"window.omit={foreign}")
    go()
    js("phase('missing')")
    test(
        "漏项独立筛选",
        f"""shown()==='{foreign}'&&!q('{row(foreign)} .pc-delivery')&&!!q('[data-pc-retry]')""",
    )
    js("window.omit=null")
    click("#pc-retry")
    test("缺项补齐重算结果", "!shown()&&q('#pc-retry').hidden&&qa('.pc-delivery').length===4")
    js("phase('')")
    js(f"window.fail='GET /api/projects/{pid}/members'")
    click(row(pid) + " [data-pc-members]")
    test("成员失败可原位重试", "visible(q('#mem-list button'))&&q('#mem-add-btn').disabled")
    js("window.fail=null")
    click("#mem-list button")
    test(
        "未指定接手人禁止转移",
        "visible(q('#mem-add-btn'))&&q('#mem-transfer').value===''&&q('#mem-transfer-btn').disabled",
    )
    js("""field('#mem-find','@STUDIO2')""")
    test("同名精确定位", f"q('#mem-add').options.length===1&&+q('#mem-add').value==={data['uid2']}")
    path = f"/api/projects/{pid}/members"
    js(
        f"""window.hold='POST {path}';window.resume=null;q('#mem-add-btn').click();q('#mem-add-btn').click()"""
    )
    test("添加成员防连点", f"!!window.resume&&writes('POST','{path}')===1&&q('#mem-find').disabled")
    js("resume()")
    test(
        "成员回执与名单一致",
        f"""q('#mem-note').textContent.includes('@studio2')&&
        visible(q('[data-rm-member="{data["uid2"]}"]'))&&q('#mem-add-btn').disabled""",
    )
    click(f'[data-rm-member="{data["uid2"]}"]')
    test(
        "移除并回到候选", "q('#mem-note').textContent.includes('移除')&&visible(q('#mem-add-btn'))"
    )
    js(
        f"""q('#mem-transfer').value='{data["uid1"]}';q('#mem-transfer').dispatchEvent(new Event('change'))"""
    )
    click("#mem-transfer-btn")
    test(
        "交接确认显示项目与账号",
        "q('[data-d-body]')?.innerText.includes('潮声手记')&&q('[data-d-body]').innerText.includes('studio1')",
    )
    click("[data-d-cancel]")
    test("取消交接未写入", "!calls.some(([p])=>p.endsWith('/transfer'))")
    click("#mem-close")
    context(pid, data["episode"])
    click("[data-pc-map]")
    test(
        "模块地图沿用当前项目",
        f"""visible(q('[data-map-project="{pid}"]'))&&qa('[data-map-row]').length===4""",
    )
    click("[data-go=projects]")
    test(
        "从地图回项目中心",
        f"""visible(q('{row(pid)} .pc-delivery')) && st.currentEpisodeId==={data["episode"]}""",
    )
    click(row(signed) + " .pc-delivery")
    test(
        "跨项目交付面板",
        f"""visible(q('[data-project-desk="{signed}"] #panel-deliver'))&&st.currentId==={signed}""",
    )
    context(signed)
    go()
    click(row(foreign) + " .pc-alert")
    test(
        "跨项目异常组",
        f"""q('#gen-status')?.value==='recovery-failed'&&q('#gen-project')?.value==='{foreign}'
      && !!q('#gen-rows [data-job="{data["last"]}"]')""",
    )
    go()
    click(row(pid) + " .pc-routes button:nth-child(2)")
    test(
        "项目队列去除旧失败筛选",
        f"""st.currentId==={pid}&&q('#gen-project')?.value==='{pid}'&&q('#gen-status')?.value===''""",
    )
    context(pid)
    go()
    click(".pc-current .pc-routes button:first-child")
    test("当前工作台", f"""visible(q('[data-project-desk="{pid}"] #panel-all'))""")
    go()
    click("[data-list]")
    js(f"""window.fail='PUT /api/context';window.oldRow=q('tr.sel');q('{row(foreign)}').click()""")
    test(
        "写回失败保留原项目",
        f"q('tr.sel')!==oldRow && st.currentId==={pid} && visible(q('tr.sel .pc-stage'))",
    )
    context(pid)
    test("写回失败提供可关闭提示", "visible(q('.toast-item[data-kind=err] .toast-x'))")
    click(".toast-item[data-kind=err] .toast-x")
    click("#pc-filter")
    js(
        f"""window.fail=null;window.calls=[];q('{row(foreign)}').dispatchEvent(new KeyboardEvent('keydown',{{key:'Enter',bubbles:true}}))"""
    )
    test(
        "键盘切换保留清单并只刷新一次",
        f"""visible(q('.pc-current[data-pc-for="{foreign}"]'))&&q('[data-list]').getAttribute('aria-pressed')==='true'
        && visible(q('tr.sel .pc-stage')) && writes('PUT','/api/context')===1 && writes('GET','/api/projects')===1""",
    )
    context(foreign)
    test(
        "切换后保留异常筛选",
        "q('#pc-filter').getAttribute('aria-pressed')==='true'&&shown().split(',').length===2",
    )
    click("#pc-filter")
    click("[data-grid]")

    js("field('#proj-search','萤火');window.fail='GET /api/member-candidates'")
    click("#btn-new-project")
    test("候选读取错误可恢复", "visible(q('#np-members button'))")
    js("field('#np-name','潮声手记');window.fail=null")
    click("#np-members button")
    test("重名提醒且不丢表单", "visible(q('#np-duplicate')) && qa('#np-members input').length===3")
    js(f"""field('#np-name','银幕测试');field('#np-tags',' 临时，临时, 海岸');
       field('#np-desc','隔离项目');field('#np-find','studio1');q('[data-np-member="{data["uid1"]}"]').click();
       field('#np-find','@studio2')""")
    test(
        "新建候选按账号区分且保留已选",
        f"""visible(q('[data-np-member="{data["uid2"]}"]'))&&
       !visible(q('[data-np-member="{data["uid1"]}"]'))&&q('#np-count').textContent.includes('1 人')&&
       q('#np-tag-hint').textContent.includes('2 / 10')""",
    )
    js(
        "window.hold='POST /api/projects';window.resume=null;q('#np-create').click();q('#np-create').click()"
    )
    test(
        "连点只新建一次",
        "!!window.resume && writes('POST','/api/projects')===1 && q('#np-create').disabled",
    )
    js("resume()")
    test(
        "新建自动揭示",
        """visible(q('tr.sel')) && q('tr.sel').dataset.name==='银幕测试'
        && q('tr.sel').dataset.phase==='empty' && visible(q('[data-pc-back]'))""",
    )
    created = js("st.currentId")
    context(created)
    roster = bc.api(f"/api/projects/{created}/members", token)
    assert [m["user_id"] for m in roster["members"]] == [data["uid1"]], roster
    assert js("st.current.tags.join(',')") == "临时,海岸"
    click("[data-pc-back]")
    test("建项后可以回到搜索结果", f"shown()==='{foreign}'")
    click("[data-pc-locate]")
    click(f'[data-more="{created}"]')
    click("#row-menu [data-act=archive]")
    test("归档影响确认", "q('[data-d-body]')?.innerText.includes('银幕测试')&&!!q('.prep-impact')")
    click("[data-d-cancel]")
    test(
        "取消不归档", f"st.currentId==={created}&&!writes('PATCH','/api/projects/{created}/status')"
    )
    click(f'[data-more="{created}"]')
    click("#row-menu [data-act=archive]")
    click("[data-d-ok]")
    test(
        "归档后顶部与列表同步回退",
        f"""st.currentId!=={created} && q('{row(created)}')?.dataset.status==='archived'
       && q('.pc-current')?.dataset.pcFor===String(st.currentId) && visible(q('tr.sel'))""",
    )
    fallback = js("st.currentId")
    if bc.api("/api/context", token)["project_id"] != fallback:
        raise AssertionError("归档当前项目更新服务器选择")
    context(fallback)
    print("通过 归档当前项目更新服务器选择")
    click("[data-status=archived]")
    test(
        "归档项目不显示生产按钮和假进度",
        f"""visible(q('{row(created)} [data-pc-restore]'))&&
      !q('{row(created)} [data-pc-link]')&&!visible(q('#pc-filter'))&&!q('{row(created)} .pc-summary')""",
    )
    path = f"/api/projects/{created}/status"
    js(f"""window.calls=[];window.hold='PATCH {path}';window.resume=null;
     q('{row(created)} [data-pc-restore]').click();q('{row(created)} [data-pc-restore]').click()""")
    test("恢复连点防护", f"!!window.resume && writes('PATCH','{path}')===1")
    js("resume()")
    test(
        "恢复后定位项目不切走当前",
        f"""visible(q('{row(created)}'))&&q('{row(created)}').dataset.status==='active'
      && st.currentId==={fallback} && visible(q('[data-pc-back]'))""",
    )
    context(fallback)
    click("[data-pc-back]")
    test("恢复后返回归档", f"shown()==='{data['archived']}'")
    click("[data-status=all]")
    click(f'[data-pick="{created}"]')
    click(f'[data-pick="{data["archived"]}"]')
    test(
        "混选按适用范围计数",
        "['archive','restore'].every(a=>q('[data-batch='+a+']').textContent.endsWith('1'))",
    )
    click("[data-batch=archive]")
    test(
        "归档确认只含适用项目",
        "q('[data-d-body]')?.innerText.includes('银幕测试')&&!q('[data-d-body]').innerText.includes('已封存的旧片')",
    )
    click("[data-d-ok]")
    test(
        "混选结果包含未操作数量",
        f"""q('{row(created)}')?.dataset.status==='archived' &&
      q('#proj-msg').textContent.includes('1 个不适用') && writes('POST','/api/projects/batch')===1""",
    )
    click(f'[data-pick="{created}"]')
    click("[data-batch=restore]")
    test(
        "批量恢复",
        f"""q('{row(created)}')?.dataset.status==='active'&&q('{row(data["archived"])}').dataset.status==='archived'&&
       q('#proj-msg').textContent.includes('已恢复在产 1 个项目')""",
    )
    click("[data-status=active]")
    click(row(created) + " [data-pc-members]")
    test(
        "新项目只加入所选账号",
        f"""visible(q('[data-rm-member="{data["uid1"]}"]'))&&qa('[data-rm-member]').length===1""",
    )
    js(
        f"""q('#mem-transfer').value='{data["uid0"]}';q('#mem-transfer').dispatchEvent(new Event('change'))"""
    )
    click("#mem-transfer-btn")
    click("[data-d-ok]")
    test(
        "交接后显示新所有人",
        f"""q('{row(created)} .pc-owner')?.textContent.includes('林川') && q('#mem-modal').hidden""",
    )
    roster = bc.api(f"/api/projects/{created}/members", token)
    assert roster["owner_id"] == data["uid0"] and js("st.user.id") in [
        m["user_id"] for m in roster["members"]
    ]
    js("window.fail='GET /api/projects'")
    go()
    test(
        "读取失败显示旧数据和重试",
        "visible(q('#proj-reload'))&&q('.project-load-error').textContent.includes('上次')",
    )
    js("window.fail=null")
    click("#proj-reload")
    test("列表重试成功", "!q('.project-load-error')&&visible(q('.pc-stage'))")
    js("window.beforeCan=st.can;st.can=code=>code==='project:read'")
    go()
    test(
        "只读无建项、协作人、归档和作业入口",
        """!q('#btn-new-project,[data-pc-members],[data-more],[data-pick],[data-pc-link*=generate]')""",
    )
    js("st.can=beforeCan")
    go()
    test("错误处理后无遗留遮挡", "!q('.toast-item[data-kind=err]')")
    js("window.scrollTo(0,0)")
    for w, h, theme in [
        (320, 568, "night"),
        (390, 844, "day"),
        (820, 1180, "night"),
        (1024, 768, "day"),
        (1280, 800, "night"),
        (2560, 1440, "day"),
    ]:
        screen.size(c, w, h, theme)
        test(f"{w} 网格无横溢", "Math.max(...bounds())<=1")
        test(
            f"{w} 封面与更多对齐",
            """qa('tr[data-id]:not([hidden])').every(tr=>{
          const a=tr.querySelector('[data-project-cover]').getBoundingClientRect(),b=tr.querySelector('[data-more]').getBoundingClientRect();
          return Math.abs(a.top+a.height/2-b.top-b.height/2)<=1 && a.right<=b.left
        })""",
        )
        if w <= 390:
            click("[data-pc-expand]")
            test(f"{w} 展开筛选", "q('[data-pc-stage]').offsetWidth>0 && visible(q('[data-tag]'))")
            click("[data-pc-expand]")
        click("[data-list]")
        test(
            f"{w} 清单无横溢", "Math.max(...bounds())<=1 && visible(q('tr.sel .pc-routes button'))"
        )
        if w in [320, 390, 820]:
            if folder:
                bc.capture(c, folder, f"新版-清单-{w}")
            click(row(pid) + " [data-pc-members]")
            test(
                f"{w} 成员与转移",
                "visible(q('#mem-add-btn')) && Math.max(...bounds())<=1&&q('#mem-close').getBoundingClientRect().bottom<=innerHeight+1",
            )
            if folder:
                bc.capture(c, folder, f"新版-成员-{w}")
            click("#mem-close")
        click("[data-grid]")
    js("""window.duplicate=st.activeProjects.find(p=>p.id!==st.currentId);window.initialName=duplicate.name;
        duplicate.name=st.current.name""")
    click("#proj-pick")
    test(
        "顶栏同名项目带编号",
        """[st.currentId,duplicate.id].every(id=>q('#proj-menu [data-id="'+id+'"] .pm-name').textContent.includes('#'+id+' ·'))""",
    )
    click("#proj-pick")
    js("duplicate.name=initialName;window.longProject=st.currentId")
    go()
    click("#pc-pending")
    test(
        "按项目筛待对账费用",
        f"""shown()==='{fallback}'&&q('tr.sel .cost-inline')?.textContent.includes('费用待对账 2 笔')""",
    )
    for w in (320, 390, 820, 1080, 1280, 1440, 2560):
        screen.size(c, w, 844)
        test(
            f"{w} 长标题与标签网格",
            "Math.max(...bounds())<=1&&q('tr.sel').scrollHeight<=q('tr.sel').clientHeight+2",
        )
        click("[data-list]")
        test(f"{w} 长标题与标签清单", "Math.max(...bounds())<=1")
        click("[data-grid]")
    screen.size(c, 1440, 900)
    click("#pc-pending")
    test("无脚本异常", "window.__errs.length===0")
    js("window.previousDocument=true")
    c.cmd("Page.reload", ignoreCache=True)
    test(
        "恢复并刷新仍在归档后的替代项目",
        f"""!window.previousDocument&&!!window.q&&
       visible(q('.pc-current[data-pc-for="{fallback}"]')) && visible(q('{row(created)} .pc-stage'))&&window.__errs.length===0""",
        12,
    )

    click("#pick-all")
    click("[data-batch=archive]")
    click("[data-d-ok]")
    test(
        "仅剩归档时无虚假当前项目",
        """!q('.pc-current')&&visible(q('#no-match'))&&q('#no-match-hint').textContent.includes('只有已归档')""",
    )
    context(None)
    click("[data-status=archived]")
    js("window.hold='PUT /api/context';window.resume=null;window.calls=[]")
    click(row(pid) + " [data-pc-restore]")
    test(
        "恢复唯一项目等待选择写回",
        f"""!!window.resume && q('{row(pid)}')?.getAttribute('aria-busy')==='true'""",
    )
    js(f"""q('{row(pid)} [data-pc-restore]').click();resume()""")
    test(
        "从全归档恢复唯一在产项目",
        f"""visible(q('{row(pid)}.sel .pc-stage'))&&q('.pc-current').dataset.pcFor==='{pid}'""",
    )
    context(pid)
    test(
        "选择写回期间没有重复恢复",
        f"""calls.filter(([p,m])=>p==='/api/projects/{pid}/status'&&m==='PATCH').length===1""",
    )
    test("归档恢复无异常", "window.__errs.length===0")


MUTATIONS = {
    "topbar": (
        "app.js",
        "if (id === store.currentId && !store.switchingProject) return;",
        "",
        "顶栏重选也保留当前集",
    ),
    "archive": (
        "store.js",
        "const saved = writeContext(next, null).catch(",
        "const saved = Promise.resolve().catch(",
        "归档当前项目更新服务器选择",
    ),
    "current": (
        "views/projects.js",
        "id === store.currentId && !store.switchingProject",
        "false",
        "重选保留当前集且零请求",
    ),
    "search": (
        "workspace/project-directory.js",
        ".normalize('NFKC').toLowerCase()",
        ".toLowerCase()",
        "宽窄字符与英文介绍",
    ),
    "progress": (
        "workspace/project-directory.js",
        "card.delivered > 0 ? 'partial'",
        "false ? 'partial'",
        "部分交付与制作阶段分离",
    ),
    "transfer": (
        "views/project-members.js",
        "transferBtn.disabled = true;\n      transferHint",
        "transferBtn.disabled = false;\n      transferHint",
        "未指定接手人禁止转移",
    ),
    "reveal": (
        "views/projects.js",
        "focusResult = created.id;",
        "focusResult = null;",
        "新建自动揭示",
    ),
    "queue": (
        "workspace/project-directory.js",
        "route('generate','队列 ↗',{ projectJobs: true })",
        "route('generate','队列 ↗')",
        "项目队列去除旧失败筛选",
    ),
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    patch = (
        bc.mutated_frontend("js/" + change[0], *change[1:3])
        if change
        else nullcontext(args.baseline)
    )
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1")
    with (
        patch as frontend,
        bc.isolated_browser(RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        data = seed(token)
        start(c, data)
        if args.screenshots:
            shots(c, args.screenshots, "原版" if args.baseline else "新版", data)
        if args.baseline:
            before(c, data)
            return
        try:
            inspect(c, token, data, args.screenshots)
        except AssertionError as exc:
            if not change or exc.args[0] != change[-1]:
                raise
            print("精确拦截", change[-1])
        else:
            if change:
                raise AssertionError("漏拦 " + change[-1])


if __name__ == "__main__":
    main()
