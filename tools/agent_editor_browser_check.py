"""编排与草案的真浏览器检查。空库、无 Worker，模拟所有规划、订阅与提交请求。"""

import argparse
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import production_browser_check as bc


SCRIPT = (
    bc.FORM_RECORDER
    + """
window.hit=s=>q(s).click();
window.set=(s,v)=>{const el=q(s); el.value=v; el.dispatchEvent(new Event(el.matches('textarea')?'input':'change',{bubbles:true}))};
window.agPosts=[]; window.cgPosts=[]; window.imports=[]; window.blocked=[];
window.projectVisits=[];
window.routes=0; window.models=0; window.sim=''; window.draft=null;
const pass=window.fetch;
const prefix='/api/agent/chatgpt/';
const route={ok:true,backend:'cloud',model:'测试模型',provider:'测试通道',needs_cloud_confirm:true,
  cost_note:'测试计价',data_out:'测试发送范围'};
const pause=()=>new Promise(r=>window.release=r);
const json=body=>Response.json(body);
const fail=message=>Response.json({detail:message},{status:409});
window.fetch=async function(u,opt={}){
  const url=new URL(u.url||u,location), path=url.pathname, method=opt.method||'GET';
  if(url.origin!==location.origin){blocked.push('外部地址');throw Error('禁止外连')}
  if(method==='POST' && path===projectVisits[0]){
    projectVisits.shift();
    return pass.apply(this,arguments);
  }
  if(path==='/api/agent/plan-options'){
    routes++;
    const local={ok:true,model:'本地测试模型',backend:'local',data_out:'不外发'};
    return json({route:sim==='blocked'?{ok:false,reason:'测试路线不可用'}:sim==='local'?local:route, default_valid_seconds:5000,
      approval_choices:[{seconds:1600,label:'短有效期'},{seconds:5000,label:'标准有效期'}]});
  }
  if(path==='/api/agent/runs'&&method==='POST'){
    agPosts.push(JSON.parse(opt.body));await pause();return fail('测试拦截提交');
  }
  if(path.startsWith(prefix)){
    const op=path.slice(prefix.length);
    if(op==='connection') return json({connected:true,sharing:true,account:'测试用户'});
    if(op==='models'){models++;return json({items:[{name:'模型甲',id:'model-a'},{name:'模型乙',id:'model-b'}]})}
    if(op==='drafts'&&method==='POST'){
      const body=JSON.parse(opt.body);cgPosts.push(body);
      draft={...body,state:'ready',steps:[
        {tool:'read',risk:'read',tool_label:'核对分镜',risk_label:'只读',why:'<img src=x>',args:{}},
        {tool:'write',risk:'write',tool_label:'记录问题',risk_label:'写入',args:{note:'<i>示例</i>'}}]};
      await pause(); return json(draft);
    }
    if(op==='drafts/'+draft?.request_id+'/accept'&&method==='POST'){
      imports.push(draft.request_id);await pause();return fail('测试接收失败');
    }
    if(op==='drafts/'+draft?.request_id&&method==='GET'){
      if(sim==='slow')await pause();
      return json(sim==='wrong'?{...draft,project_id:draft.project_id+99}:
        sim==='wrong-id'?{...draft,request_id:'unknown'}:sim==='imported'?{...draft,run_id:85}:draft);
    }
    blocked.push(path);throw Error(path);
  }
  if(method!=='GET'&&path!=='/api/context'){blocked.push(path);throw Error(path)}
  return pass.apply(this,arguments);
};
"""
)


def visit(c, name):
    clear = c.cmd("Page.addScriptToEvaluateOnNewDocument", source="sessionStorage.clear()")
    c.cmd("Page.navigate", url=bc.BASE + f"/?editor={name}#agents/0")
    assert bc.wait_for(
        c,
        f"""location.search==='?editor={name}' && window.q &&
        q('[data-cg-account]')?.textContent.includes('测试用户')""",
        timeout=15,
    ), c.eval("[document.body.innerText.slice(-350),__errs]")
    c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=clear["identifier"])


def replan_samples(token, project, first, second):
    import config
    from repositories.agents import agent_runs

    assert config.DB_PATH.resolve().is_relative_to(bc.mc.TMP.resolve())
    other = bc.api("/api/projects", token, "POST", {"name": "其他作品"})["id"]
    rows = []
    for pid, eid in [(project, first), (project, first), (project, second), (other, None)]:
        rid = agent_runs.create({
            "project_id": pid, "episode_id": eid, "goal": "同名任务复查",
            "created_by": bc.mc._admin_id(),
        })["id"]
        agent_runs.set_plan_status(rid, "failed")
        agent_runs.finish(rid)
        rows.append(rid)
    return rows, other


def replan_drafts(c, samples, pid):
    (a, b, second, foreign), other = samples
    js = c.eval

    def check(name, expr):
        assert js(f"Boolean({expr})"), (name, expr, js("[location.hash,__errs,blocked]"))
        print("通过 ·", name, flush=True)

    def open_run(rid, project=pid):
        js(f"""(async()=>{{
          if(q('#ag-modal'))hit('[data-ag-close]');
          const {{gotoEntry}}=await import('/js/goto.js');
          return gotoEntry({{module:'agents',sub:0,param:{rid},project_id:{project},switchProject:true}});
        }})()""")
        selector = f'#ag-run-detail[data-run-id="{rid}"] [data-ag-replan]'
        assert bc.wait_for(c, f"!!q('{selector}')") is True, selector
        js(f"hit('{selector}')")
        assert bc.wait_for(c, "!!q('#ag-goal') && !q('[data-ag-submit]').disabled") is True

    def resume():
        js("hit('#ag-modal [data-draft-action=resume]')")
        assert bc.wait_for(c, "!q('[data-ag-submit]').disabled") is True

    open_run(a)
    js("set('#ag-goal','任务甲未提交草稿');set('#ag-ep',ep2);set('#ag-valid','1600')")
    assert bc.wait_for(c, "!q('[data-ag-submit]').disabled") is True
    js("hit('#ag-cloud')")
    open_run(b)
    check("同集同名任务独立草稿", "!q('#ag-modal .draft-offer') && +q('#ag-ep').value===ep1")
    js("set('#ag-goal','任务乙单独保留')")
    open_run(second)
    check("重新规划不串其他集", "!q('#ag-modal .draft-offer') && +q('#ag-ep').value===ep2")
    js(f"projectVisits=['/api/projects/{other}/open','/api/projects/{pid}/open']")
    open_run(foreign, other)
    check("重新规划不串其他项目", "!q('#ag-modal .draft-offer') && !q('#ag-ep').value")
    open_run(a)
    resume()
    check(
        "跨项目往返恢复甲的目标与有效期，重新授权",
        f"""q('#ag-title').textContent.includes('任务 #{a}') && q('#ag-goal').value==='任务甲未提交草稿'
        && +q('#ag-ep').value===ep2 && q('#ag-valid').value==='1600' && !q('#ag-cloud').checked""",
    )
    open_run(b)
    resume()
    check("乙的目标未被甲覆盖", "q('#ag-goal').value==='任务乙单独保留' && +q('#ag-ep').value===ep1")
    js("""(async()=>{
        const {store}=await import('/js/store.js'), {tabDraft}=await import('/js/studio/drafts.js');
        window.oldRun=tabDraft('agent-goal',store.currentId,String(ep2),'replan');
        oldRun.write({'ag-goal':'旧版重新规划草稿',episode:String(ep1),valid:'1600'});
    })()""")
    open_run(second)
    check(
        "旧版重新规划明确提示来源不明且不自动填入",
        """q('#ag-modal .draft-offer')?.textContent.includes('来源任务不明')
        && q('#ag-goal').value==='同名任务复查' && +q('#ag-ep').value===ep2 && oldRun.read()""",
    )
    js("hit('#ag-cloud')")
    resume()
    check(
        "主动恢复旧版重新规划，撤销旧授权",
        """q('#ag-goal').value==='旧版重新规划草稿' && +q('#ag-ep').value===ep1
        && q('#ag-valid').value==='1600' && !q('#ag-cloud').checked && !oldRun.read()""",
    )
    check("恢复不发起任务", "!projectVisits.length && !agPosts.length && !blocked.length && !__errs.length")
    js("hit('[data-ag-close]')")
    before = js("performance.timeOrigin")
    c.cmd("Page.reload", ignoreCache=True)
    bc.mc.wait_document(c, "agents", f'#ag-run-detail[data-run-id="{second}"] [data-ag-replan]', before)
    js("hit('[data-ag-replan]')")
    assert bc.wait_for(c, "!!q('#ag-modal [data-draft-action=resume]')") is True
    check("重载后仅提供已迁移的本任务草稿", "!q('.draft-offer').innerText.includes('来源任务不明')")
    resume()
    check(
        "重载后保留迁移内容与分集",
        """q('#ag-goal').value==='旧版重新规划草稿' && +q('#ag-ep').value===ep1
        && !q('#ag-cloud').checked && !agPosts.length && !blocked.length && !__errs.length""",
    )


def exercise(c):
    js = c.eval

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8), (
            expr,
            js("[document.body.innerText.slice(-350),__errs,blocked]"),
        )

    def check(name, expr):
        assert js(f"!!({expr})"), (
            name,
            expr,
            js("[document.body.innerText.slice(-350),__errs,blocked]"),
        )
        print("通过 ·", name, flush=True)

    check("折叠时不请求套餐模型", "models===0 && !q('[data-chatgpt-plan]').open")
    js("hit('[data-ag-tpl=preflight]');hit('[data-ag-tpl=preflight]')")
    wait("!!q('#ag-goal') && !q('[data-ag-submit]').disabled")
    check(
        "连点只准备一次，模板可见实际数据范围、费用和服务端默认时限",
        "routes===1 && q('#ag-route').textContent.includes('测试计价') && q('#ag-route').textContent.includes('测试发送范围') && q('#ag-valid').value==='5000'",
    )
    js("""set('#ag-goal','测试自定义模板目标');set('#ag-ep',ep2);set('#ag-valid','1600')""")
    wait("!q('[data-ag-submit]').disabled")
    js("hit('#ag-cloud');hit('[data-ag-close]');hit('[data-ag-tpl=shot-audit]')")
    wait("!!q('#ag-goal')")
    check("不同模板的草稿分开", "!q('#ag-modal .draft-offer')")
    js("hit('[data-ag-close]');hit('[data-ag-tpl=preflight]')")
    wait("!!q('#ag-modal [data-draft-action=resume]')")
    js("hit('#ag-modal [data-draft-action=resume]')")
    wait("!q('[data-ag-submit]').disabled")
    check(
        "恢复目标、分集及时限，授权始终留空",
        """q('#ag-goal').value==='测试自定义模板目标' &&
        +q('#ag-ep').value===ep2 && q('#ag-valid').value==='1600' && !q('#ag-cloud').checked""",
    )
    js("sim='blocked';set('#ag-goal','暂时没有可用路线')")
    wait("q('#ag-route').textContent.includes('测试路线不可用')")
    check(
        "路线不可用时拦截提交并提供重读", "q('[data-ag-submit]').disabled && !q('#ag-retry').hidden"
    )
    js("sim='';hit('#ag-retry')")
    wait("!q('[data-ag-submit]').disabled")
    js("hit('[data-ag-submit]')")
    check("未经云端授权不能提交", "agPosts.length===0 && !q('#ag-modal-err').hidden")
    js("hit('#ag-cloud');hit('[data-ag-submit]');hit('[data-ag-submit]');hit('[data-ag-close]')")
    wait("typeof release==='function' && agPosts.length>0")
    check(
        "提交互斥，发送所选范围和授权",
        """agPosts.length===1 && agPosts[0].episode_id===ep2 &&
        agPosts[0].approval_valid_seconds===1600 && agPosts[0].user_confirmed_cloud && !!q('#ag-modal')""",
    )
    js("release()")
    wait("!q('[data-ag-submit]').disabled && !q('#ag-modal-err').hidden")
    check(
        "失败保留输入并撤销授权",
        "!q('#ag-cloud').checked && q('#ag-goal').value==='暂时没有可用路线'",
    )
    js("hit('#ag-cloud');hit('[data-ag-submit]')")
    wait("agPosts.length===2")
    check(
        "同一请求重试复用幂等键",
        "!!agPosts[1].idempotency_key && agPosts[1].idempotency_key===agPosts[0].idempotency_key",
    )
    js("release()")
    wait("!q('[data-ag-close]').disabled")
    for width, height in [(320, 568), (844, 390), (820, 1180), (1280, 800)]:
        bc.viewport(c, width, height)
        check(
            f"{width} 编排弹窗无横向溢出，操作栏在屏内",
            """q('#ag-modal .modal-body').scrollWidth<=q('#ag-modal .modal-body').clientWidth+1 &&
            q('[data-ag-submit]').getBoundingClientRect().bottom<=innerHeight+1 && q('[data-ag-close]').getBoundingClientRect().top>=0""",
        )
    js("sim='local'; set('#ag-ep',ep1)")
    wait("q('#ag-route').textContent.includes('不外发')")
    check(
        "本地路线可直接提交且不展示云端授权",
        "!q('[data-ag-submit]').disabled && q('#ag-cloud-line').hidden && !q('#ag-cloud').checked",
    )
    js("""(async()=>{
        sim='';hit('[data-ag-close]');
        const {store}=await import('/js/store.js'), {tabDraft}=await import('/js/studio/drafts.js');
        window.legacy=tabDraft('agent-goal',store.currentId,String(store.currentEpisodeId||''),'preset');
        legacy.write({'ag-goal':'旧版文字草稿'});hit('[data-ag-new]');
    })()""")
    wait("!!q('#ag-modal [data-draft-action=resume]')")
    check("旧版模板文字不自动填入空白表单", "!q('#ag-goal').value && !!legacy.read()")
    js("hit('#ag-modal [data-draft-action=resume]')")
    wait("!q('[data-ag-submit]').disabled")
    check(
        "主动迁移旧版文字后重新预览并保留授权空白",
        "q('#ag-goal').value==='旧版文字草稿' && !q('#ag-cloud').checked && !legacy.read()",
    )
    js("hit('[data-ag-close]'); q('[data-chatgpt-plan]').open=true")
    wait("q('[data-cg-model]').length===3 && !q('[data-cg-model]').disabled")
    js(
        """set('[data-cg-model]','model-a');set('[data-cg-goal]','人工核对本集分镜');hit('[data-cg-consent]')"""
    )
    check("可用模型和有效目标允许主动授权", "!q('[data-cg-generate]').disabled && models===1")
    js("set('[data-cg-episode]',ep2)")
    check(
        "分集变更撤销套餐授权",
        "q('[data-cg-generate]').disabled && !q('[data-cg-consent]').checked",
    )
    js("hit('[data-cg-consent]');q('[data-cg-model]').value='model-b';hit('[data-cg-generate]')")
    check(
        "未经 change 事件回填的模型也须重新授权",
        "q('[data-cg-generate]').disabled && !q('[data-cg-consent]').checked && !cgPosts.length",
    )
    js("""Object.defineProperty(crypto,'randomUUID',{value:undefined});
        hit('[data-cg-consent]');hit('[data-cg-generate]');hit('[data-cg-generate]');hit('[data-cg-recover]')""")
    wait("cgPosts.length>0")
    check(
        "HTTP 局域网可生成有效请求号且生成期间互斥",
        """cgPosts.length===1 && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(cgPosts[0].request_id) &&
            cgPosts[0].episode_id===ep2 && cgPosts[0].confirmed && q('[data-cg-recover]').disabled""",
    )
    js("release()")
    wait("!q('[data-cg-accept]').disabled")
    check(
        "结果展示原始范围和风险，不解释模型返回的 HTML",
        """q('[data-cg-result]').textContent.includes('海边') && q('[data-cg-result]').textContent.includes('1 步需审批')
              && !q('[data-cg-result] img,[data-cg-result] i') && !q('[data-cg-consent]').checked""",
    )
    js("set('[data-cg-episode]',ep1);hit('[data-cg-accept]')")
    check("修改范围不能直接接收旧草案", "q('[data-cg-accept]').hidden && !imports.length")
    for mode, name in [("wrong", "项目"), ("wrong-id", "请求编号")]:
        js(f"sim='{mode}';hit('[data-cg-recover]')")
        wait("!q('[data-cg-recover]').disabled")
        check(
            f"不导入{name}不匹配的草案",
            "q('[data-cg-accept]').hidden && q('[data-cg-notice]').textContent.includes('阻止导入')",
        )
    js("sim='slow';hit('[data-cg-recover]');hit('[data-cg-generate]')")
    check(
        "慢查询与新生成互斥",
        "q('[data-cg-consent]').disabled && q('[data-cg-generate]').disabled && cgPosts.length===1",
    )
    js("release()")
    wait("!q('[data-cg-accept]').disabled")
    check(
        "查询展示的是草案分集",
        "q('[data-cg-result]').textContent.includes('海边') && +q('[data-cg-episode]').value===ep1",
    )
    for width, height in [(320, 568), (390, 844), (820, 1180)]:
        bc.viewport(c, width, height)
        if not bc.wait_for(c, "document.documentElement.scrollWidth<=innerWidth+1", timeout=1):
            print(
                js("""[innerWidth,document.documentElement.scrollWidth,
                  qa('.ax-center *').filter(el=>el.getBoundingClientRect().right>innerWidth+1)
                    .map(el=>[el.className||el.tagName, Math.round(el.getBoundingClientRect().right)]).slice(0,15)]""")
            )
        check(f"{width} 草案页无横向溢出", "document.documentElement.scrollWidth<=innerWidth+1")
    js("hit('[data-cg-accept]');hit('[data-cg-accept]')")
    wait("imports.length>0")
    check("连点只导入展示中的草案一次", "imports.length===1 && imports[0]===cgPosts[0].request_id")
    js("release()")
    wait("q('[data-cg-notice]').textContent.includes('测试接收失败')")
    js("sim='imported';hit('[data-cg-recover]')")
    wait("!q('[data-cg-recover]').disabled")
    check(
        "已导入的草案引导查看原运行",
        "q('[data-cg-accept]').textContent.includes('#85') && imports.length===1",
    )
    js("hit('[data-cg-accept]')")
    wait("location.hash.includes('agents/0/a85')")
    check(
        "已导入的草案打开运行并清理请求标记",
        "imports.length===1 && !Object.keys(sessionStorage).some(k=>k.startsWith('fv.chatgpt.draft.'))",
    )
    check("无意外请求及脚本错误", "!blocked.length && !__errs.length && cgPosts.length===1")


MUTATIONS = [
    (
        "agent-editor",
        "id || (goal ? 'preset' : 'new')",
        "(goal ? 'preset' : 'new')",
        "不同模板的草稿分开",
    ),
    ("chatgpt-plan", "episode.addEventListener('change', changed);", "", "分集变更撤销套餐授权"),
    ("chatgpt-plan", " || consentFor !== target()", "", "未经 change 事件回填的模型也须重新授权"),
    ("chatgpt-plan", " || out.project_id !== projectId", "", "不导入项目不匹配的草案"),
    ("chatgpt-plan", "out.request_id !== id || ", "", "不导入请求编号不匹配的草案"),
    ("agent-editor", "id: `replan-${run}`", "id: 'replan'", "同集同名任务独立草稿"),
    ("agent-editor", "if (replan) restoreScope(previous);", "", "主动恢复旧版重新规划，撤销旧授权"),
]


def main(mutations):
    with tempfile.TemporaryDirectory(prefix="agent-editor-") as tmp:
        frontend = Path(tmp) / "frontend"
        shutil.copytree(bc.mc.H.FRONTEND, frontend)
        with bc.isolated_browser(SCRIPT, frontend=frontend) as (c, token), closing(c.s):
            pid = bc.api("/api/projects", token, "POST", {"name": "草案演练"})["id"]
            ep1, ep2 = [
                bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": name})["id"]
                for name in ("书房", "海边")
            ]
            samples = replan_samples(token, pid, ep1, ep2)
            bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": ep1})
            c.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source=f"window.ep1={ep1};window.ep2={ep2};",
            )
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            for n, (file, needle, change, target) in enumerate(MUTATIONS if mutations else []):
                path = frontend / "js" / "views" / (file + ".js")
                original = path.read_text(encoding="utf-8")
                assert original.count(needle) == 1, needle
                path.write_text(original.replace(needle, change), encoding="utf-8")
                try:
                    bc.viewport(c, 1440, 900)
                    visit(c, f"mutate{n}")
                    exercise(c)
                    visit(c, f"replan{n}")
                    replan_drafts(c, samples, pid)
                except AssertionError as e:
                    if e.args[0][0] != target:
                        raise
                    print("变异已验红 ·", target, flush=True)
                else:
                    raise AssertionError(f"变异漏检 · {target}")
                finally:
                    path.write_text(original, encoding="utf-8")
            bc.viewport(c, 1440, 900)
            visit(c, "normal")
            exercise(c)
            visit(c, "replan")
            replan_drafts(c, samples, pid)
            print("编排与草案隔离回归通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutations", action="store_true")
    main(parser.parse_args().mutations)
