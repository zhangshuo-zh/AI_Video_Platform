"""LoRA 分栏、交接和轮询回归。仅使用隔离项目，禁止真实训练、预检和对外调用。"""

import argparse
import json
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

from desktop_training_case import seed_training
from desktop_workspace_browser_check import bc, seed

SCRIPT = """
window.q = s=>document.querySelector(s);
window.qa = s=>Array.from(document.querySelectorAll(s));
window.set = (node,value)=>{
  const el=typeof node==='string'?q(node):node;
  el.value=value;
  for(const type of ['input','change']) el.dispatchEvent(new Event(type,{bubbles:true}));
};
window.hit = s=>{const el=q(s); if(!el||el.disabled||!el.getClientRects().length)throw Error(s);el.click()};
window.setStage=i=>hit('[data-stage="'+i+'"]');
window.forbidden=[];
window.tries=[];window.loads=0;window.writes=[];window.fault=false;
const original=window.fetch;
window.fetch=async function(url, opts={}){
  const path=new URL(url.url||url,location).pathname, method=opts.method||'GET';
  if(path===window.trainingPath && method==='GET'){
    if(new URL(url.url||url,location).searchParams.has('library')){
      if(window.breakLibrary) return Response.json({detail:'模拟读取中断'},{status:503});
      return original.apply(this,arguments);
    }
    loads++;
    if(window.removed){
      const r=await original.apply(this,arguments), data=await r.json();
      data.assets=data.assets.filter(a=>a.asset!==ctx.aid || a.ref!==window.removed);
      data.cloud=null;
      data.local_nodes.push({id:50002,display_name:'备用测试实例'});
      return Response.json(data);
    }
    if(window.fault) return Response.json({detail:'测试断开'},{status:503});
  }
  if(method!=='GET' && path.startsWith('/api/')){
    if(path===window.trainingPath+'/datasets') writes.push(JSON.parse(opts.body));
    else if(path===window.trainingPath+'/check'){
      tries.push(JSON.parse(opts.body));
      if(window.pauseCheck) {
        await new Promise(resolve=>window.finishCheck=resolve);
        if(window.failCheck) return Response.json({detail:'预检模拟中断'},{status:503});
      }
      return Response.json({count:2,issues:[]});
    }else {forbidden.push(path);throw Error('不允许写入 '+path);}
  }
  return original.apply(this,arguments);
};
"""


def create(token):
    pid, eid, rows = seed(token)
    s = seed_training(token, pid, eid, rows)
    from db import get_conn
    from repositories.jobs import jobs
    from repositories.content import assets

    assert bc.mc.TMP.resolve().is_dir()
    plan = next(
        t["plan"]
        for t in bc.api(f"/api/workbench/{pid}/training", token)["tasks"]
        if t["id"] == s["jid"]
    )
    s.update(pid=pid, eid=eid)
    s["other"] = assets.create(pid, "character", "备用角色", "", "", [])["id"]
    from shutil import copyfile

    paths = [f"{s['other']}/extra.png"]
    child = bc.mc.TMP / "files" / paths[0]
    child.parent.mkdir(parents=True, exist_ok=True)
    copyfile(bc.mc.TMP / "files" / str(s["aid"]) / "ref0.png", child)
    with get_conn() as c:
        c.execute("UPDATE asset SET ref_images=? WHERE id=?", (json.dumps(paths), s["other"]))
    for state, ratio, msg in [
        ("failed", 0.16, "未找到底模文件，请检查本机路径。"),
        ("running", 0.63, ""),
        ("queued", 0, ""),
    ]:
        name = (
            plan["name"]
            + " · "
            + dict(failed="全身试验", running="衣纹细节", queued="侧面复训")[state]
        )
        jid = jobs.create(
            dict(
                project_id=pid,
                execution_mode="local",
                capability="image",
                kind="image",
                model_code="sdxl",
                created_by=bc.mc._admin_id(),
                provider_code="sd-scripts",
                prompt_snapshot=name,
                params=dict(plan=plan),
            )
        )["id"]
        with get_conn() as c:
            c.execute(
                "UPDATE job SET status=?,progress=?,error_message=? WHERE id=?",
                (state, ratio, msg, jid),
            )
        s[state] = jid
    return s


SIZES = [
    (1440, 900),
    (1280, 800),
    (2560, 1440),
    (1024, 768),
    (820, 1180),
    (390, 844),
    (320, 568),
    (844, 390),
]


def shot_series(c, out, old):
    js = c.eval
    out.mkdir(exist_ok=True, parents=True)
    js("""set('[data-owner-filter]',ctx.aid);hit('[data-set=all]');""")
    js("""
    ['正面','侧身','表情'].forEach((v,i)=>set(qa('.wb-sample:not([hidden]) [data-wb-view]')[i],v));set('#wb-plan [name=name]','织微衣纹');hit('[data-set=sweep]')""")
    print(
        js(
            "[ctx.count,ctx.aid,q('[data-owner-filter]').value,qa('[data-img]:checked').length,qa('.wb-sample').map(x=>x.dataset.owner),q('#wb-note').innerText,__errs]"
        ),
        flush=True,
    )
    assert bc.wait_for(c, "qa('[data-img]:checked').length===ctx.count-3")
    for w, h in SIZES:
        bc.viewport(c, w, h)
        theme = "night" if w in (1280, 390, 844) else "day"
        for _ in range(3):
            if js("document.documentElement.dataset.theme") == theme:
                break
            js("hit('.topbar [data-theme-toggle]')")
        assert bc.wait_for(c, f"document.documentElement.dataset.theme==='{theme}'")
        for i, key in [(0, "选图"), (2, "评估"), (3, "进度")]:
            js(f"setStage({i})")
            if i == 2:
                js(
                    """set('[data-point-picker=A]',ctx.jid+'-100');set('[data-point-picker=B]',ctx.jid+'-200');hit('[data-angle="1"]')"""
                )
            js("window.scrollTo({top:0,behavior:'instant'});q('.wb-images').scrollTop=0")
            bc.capture(c, out, f"{key}-{w}", delay=310)
            values = js("""(()=>{let items=qa('.wb-sample:not([hidden])'),frame=q('.wb-images').getBoundingClientRect(), rect=e=>e.getBoundingClientRect(), bottom=Math.min(window.innerHeight,frame.bottom);
            return [document.documentElement.scrollWidth-innerWidth,items.filter(e=>rect(e).bottom<=bottom&&rect(e).top>=frame.top).length,Math.round(rect(q('[data-op=check]')).bottom),Math.round(rect(q('[data-set=save]')).bottom),Math.round(rect(q('[data-pane="3"]')).height)];})()""")
            print(key, w, values, flush=True)
            assert old or values[0] <= 1, (key, w, values)
        if w in [1440, 1280, 390, 820, 320]:
            js("setStage(0);q('.ls-controls').scrollIntoView({block:'end',behavior:'instant'})")
            bc.capture(c, out, f"参数-{w}", delay=280)
    assert not js("window.__errs"), js("window.__errs")


def run(frontend=None, out=None, old=False, mutations=False):
    with bc.isolated_browser(SCRIPT, frontend=frontend) as (c, token), closing(c.s):
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        sample = create(token)
        bc.viewport(c, 1440, 900)
        c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source="window.ctx="
            + json.dumps(sample)
            + ";window.trainingPath='/api/workbench/'+ctx.pid+'/training';",
        )
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)

        def visit(n):
            c.cmd("Page.navigate", url=bc.BASE + f"/?bench={n}#models/4")
            assert bc.wait_for(
                c,
                f"location.search==='?bench={n}' && window.q && !!q('[data-stage]') && !q('#wb-note').textContent",
                timeout=12,
            ), c.eval("document.body.innerText.slice(0,350)")

        if mutations:
            for n, (file, needle, bad, label) in enumerate(MUTATIONS):
                path = frontend / file
                original = path.read_text()
                assert original.count(needle) == 1, needle
                try:
                    path.write_text(original.replace(needle, bad))
                    visit(n)
                    exercise(c, sample)
                except AssertionError as err:
                    if err.args[0][0] != label:
                        raise
                    print("精确拦截", label, flush=True)
                else:
                    raise AssertionError("漏检 " + label)
                finally:
                    path.write_text(original)
        visit("normal")
        if out:
            shot_series(c, out, old)
        if not old:
            if out:
                bc.viewport(c, 1440, 900)
                visit("exercise")
            exercise(c, sample, out)
        assert not c.eval("window.__errs.length"), c.eval("window.__errs")


def exercise(c, s, out=None):
    js = c.eval

    def check(label, expr, timeout=3):
        if bc.wait_for(c, "Boolean(" + expr + ")", timeout=timeout) is not True:
            raise AssertionError(
                (
                    label,
                    expr,
                    js(
                        "[location.hash,document.hasFocus(),document.activeElement.tagName,q('[data-visible]')?.textContent,window.__errs,window.forbidden,q('#wb-note')?.textContent,q('#wb-confirm')?.textContent,q('[data-read-error]')?.textContent,document.body.innerText.slice(0,250)]"
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(sel):
        js("hit(" + json.dumps(sel) + ")")

    def snap(name):
        if out:
            bc.capture(c, out, name, delay=230)

    def panel(sel):
        js("q(" + json.dumps(sel) + ').scrollIntoView({block:"start",behavior:"instant"})')

    jid = s["jid"]
    target = f'[data-training="{s["running"]}"]'
    first = f'[data-point="{jid}-100"]'
    second = f'[data-point="{jid}-200"]'
    final = f'[data-point="{jid}-0"]'
    check(
        "进度关联到具体轮次",
        f"q('{target} progress').value===.63 && q('{target} .ts-progress strong').textContent==='63%'",
    )
    js("""window.cards=()=>qa('.wb-sample').filter(r=>+r.dataset.owner===ctx.aid);
    window.caption=i=>cards()[i].querySelector('[data-caption]');
    window.view=i=>cards()[i].querySelector('[data-wb-view]');
    window.picked=i=>cards()[i].querySelector('[data-img]');
    set('[data-owner-filter]',ctx.aid);set('[name=name]','镜头_01');hit('[data-set=all]')""")
    check(
        "不选中其他资产",
        "qa('[data-img]:checked').length===ctx.count && cards().every(r=>r.querySelector('[data-img]').checked)",
    )
    js("set(view(0),'正面');set(view(1),'正面')")
    check(
        "重复角度禁止保存",
        "q('[data-set=save]').disabled && !q('[data-ts-issue]').hidden && !picked(1).checked",
    )
    js("set(view(1),'侧身');set(view(2),'表情');set(caption(3),'')")
    check(
        "空标注阻止预检",
        "q('[data-op=check]').disabled && caption(3).getAttribute('aria-invalid')==='true'",
    )
    js("set('[data-sample-mode]','hold');hit('[data-ts-issue]')")
    check("从筛选外定位到缺失标注", "document.activeElement===caption(3) && !cards()[3].hidden")
    js("""set(caption(3),'侧影'); set(caption(4),'原稿');set('[data-owner-filter]',ctx.aid);
    window.oldHold=caption(0).value;set('[data-find-sample]','侧影');hit('[data-batch-toggle]');
    set('[data-batch-text]','月白');hit('[data-batch-apply]')""")
    check(
        "只批注可见训练图",
        "caption(3).value==='侧影, 月白' && caption(4).value==='原稿' && caption(0).value===oldHold",
    )
    click("[data-batch-undo]")
    check("撤销还原原始文本", "caption(3).value==='侧影'")
    js(
        "set('[data-find-sample]','');set('[data-batch-mode]','repeat');set('[data-batch-repeat]',3);hit('[data-batch-apply]')"
    )
    check(
        "留出不参加批量采样",
        "cards()[0].querySelector('[data-repeat]').value==='1' && cards()[3].querySelector('[data-repeat]').value==='3'",
    )
    js("set(cards()[3].querySelector('[data-repeat]'),4);hit('[data-batch-undo]')")
    check("撤销不覆盖新输入", "cards()[3].querySelector('[data-repeat]').value==='4'")
    js(
        "set('[data-batch-mode]','append');set('[data-batch-text]','长'.repeat(512));hit('[data-batch-apply]')"
    )
    check(
        "超长修改整体拒绝",
        "caption(3).value==='侧影' && q('[data-batch-tip]').textContent.includes('512')",
    )
    js("set('[data-batch-text]','织纹');hit('[data-display]');hit('[data-batch-apply]')")
    snap("批量标注")
    js(
        "hit('[data-batch-toggle]');set('[data-sample-mode]','train');set('[data-find-sample]','侧影');caption(3).focus();set(caption(3),'手工修改')"
    )
    check("编辑中保留焦点", "document.activeElement===caption(3)&&!cards()[3].hidden")
    js("caption(3).blur()")
    check("失焦后应用筛选与计数", "cards()[3].hidden && q('[data-visible]').textContent==='0'")
    js("set('[data-find-sample]','');set('[data-sample-mode]','');set('[name=name]','错 名')")
    check(
        "名称校验",
        "q('[data-set=save]').disabled && q('[name=name]').getAttribute('aria-invalid')==='true'",
    )
    js("set('[name=name]','版本-1');set('[data-cloud]','fixture');set('[name=rank]',32)")
    check(
        "云端预设漂移禁止预检",
        "q('[data-op=check]').disabled && q('#ts-param-tip').textContent.includes('Rank 8')",
    )
    js("set('[data-cloud]','');hit('[data-set=sweep]')")
    click("[data-set=save]")
    check(
        "训练集保存不含留出图及云端选择",
        "writes.length===1&&!writes[0].cloud && writes[0].plan.samples.length===ctx.count-3 && writes[0].holdouts.length===3 && q('[data-saved]').value && !q('#wb-note').textContent",
        10,
    )
    js("set('[name=steps]',320)")
    check("已保存版本差异提示", "q('[data-saved-info]').textContent.includes('步数')")
    snap("版本差异")
    js("hit('[data-op=check]')")
    check("通过预检仅解锁提交", "tries.length===1&&!q('[data-op=train]').disabled")
    js("set('[data-find-sample]','未命中')")
    check("筛选不改变预检凭据", """!q('[data-op=train]').disabled
        && q('[data-next]').textContent.includes('预检通过') && tries.length===1""")
    js("set('[data-find-sample]','');window.pauseCheck=true;window.failCheck=true;hit('[data-op=check]')")
    check("重新预检撤下通过提示", """typeof finishCheck==='function' && q('[data-op=train]').disabled
        && !q('[data-next]').textContent.includes('可以提交')""")
    js("window.pauseCheck=false;finishCheck()")
    check("断网预检不能报告可提交", """q('[data-op=train]').disabled && q('#wb-confirm').textContent
        && q('[data-next]').textContent.includes('预检失败') && !forbidden.length""")
    snap("预检中断")
    js("hit('[data-op=check]')")
    check("预检恢复仅解锁", "tries.length===3&&!q('[data-op=train]').disabled && !forbidden.length")
    js("set('[name=seed]',107)")
    check("改种子使预检失效", "q('[data-op=train]').disabled && !q('#wb-confirm').textContent")
    check("改参数撤下可提交提示", "!q('[data-next]').textContent.includes('可以提交')")
    js("window.pauseCheck=true;window.failCheck=false;window.finishCheck=null;hit('[data-op=check]')")
    check("旧预检等待中", "typeof finishCheck==='function' && tries.length===4")
    js("set('[name=seed]',108);set('[name=seed]',107);window.pauseCheck=false;finishCheck()")
    check("改回原数值也不接收旧预检", """!q('#wb-note').textContent && !q('#wb-confirm').textContent
        && !q('[data-next]').textContent.includes('可以提交') && q('[data-op=train]').disabled""")
    js("hit('[data-tracking]');hit('[data-task-scope=live]')")
    check(
        "仅进行中的训练轮次",
        f"qa('[data-training]:not([hidden])').length===2 && !q('{target}').hidden",
    )
    click("[data-task-scope=release]")
    check(
        "只显示正式检查点", f"q('{first}').hidden && q('{second}').hidden && !q('{final}').hidden"
    )
    snap("正式版筛选")
    js("hit('[data-task-reset]');set('[data-task-query]','studio-200.safetensors')")
    check("按权重精确搜索", f"!q('{second}').hidden && q('{final}').hidden")
    click(second + " [data-op=pair]")
    check(
        "单击对比定位到 A 栏",
        f"q('[data-point-picker=A]').value==='{jid}-200' && q('.ts-delta').textContent.includes('权重步数')",
    )
    js("""window.ref=q('[data-point-picker=A]');window.photo=q('[data-side=A] img');
        window.total=loads;hit('[data-op=refresh]')""")
    check(
        "刷新保留对比节点",
        "loads>total && q('#wb-note').textContent==='' && ref===q('[data-point-picker=A]') && photo.isConnected",
    )
    js("setStage(3);hit('[data-task-reset]')")
    click(first + " summary")
    panel(first)
    snap("审核证据")
    js("window.fault=true;hit('[data-op=refresh]')")
    check("断网保留证据并提示", f"!q('[data-read-error]').hidden && q('{first} details').open")
    js("window.fault=false;window.total=loads;window.oldEvidence=q('[data-point] details')")
    check(
        "自动恢复并保留证据",
        "loads>total && q('[data-read-error]').hidden && oldEvidence.isConnected",
        9,
    )
    click(target + " [data-op=logs]")
    check(
        "日志对应当前作业",
        f"q('.ts-log b').textContent.includes('#{s['running']}') && !q('.ts-log').hidden && !q('#wb-note').textContent",
    )
    click("[data-log-close]")
    click(target + " [data-op=job]")
    link = f'[data-mh-job="{s["running"]}"][data-subpage="4"]'
    check("训练轮次定位到生成作业", f"!!q('{link}') && q('{link}').getClientRects().length", 10)
    snap("生成作业")
    click(link)
    check(
        "生成中心返回同一训练轮次",
        f"q('{target}')?.hasAttribute('data-located') && !q('[data-pane=\"3\"]').hidden",
        10,
    )
    click("[data-op=monitor]")
    check("监控支持返回训练", "q('[data-run-link=back]')?.textContent==='返回训练中心'", 8)
    snap("监控联动")
    click("[data-run-link=back]")
    check("监控返回并保留轮次", f"q('{target}')?.hasAttribute('data-located')", 10)
    js("setStage(0)")
    check("同项目显示可恢复的编辑", "!q('.ts-resume').hidden")
    click("[data-set=resume]")
    check(
        "恢复不带预检或授权",
        "caption(3).value==='手工修改' && q('[name=seed]').value==='107' && q('[data-cloud]').value==='' && q('[data-op=train]').disabled",
    )
    js("set('[data-owner-filter]',ctx.aid);hit('[data-set=assets]')")
    check(
        "返回对应资产参考图",
        "location.hash.endsWith('/a'+ctx.aid) && q('[data-ref-train]')?.getClientRects().length",
        10,
    )
    snap("资产参考图")
    click("[data-ref-train]")
    check(
        "从详情返回只筛选该角色",
        "q('[data-owner-filter]')?.value==ctx.aid && !qa('[data-img]:checked').length && !q('.ts-resume').hidden",
        10,
    )
    snap("草稿恢复")
    click("[data-set=resume]")
    js(
        """set('[data-cloud]','fixture');window.removed=writes[0].plan.samples[0].ref;hit('[data-op=refresh]')"""
    )
    check(
        "移除图与节点切换提示",
        "!q('[data-cloud]') && q('[data-source-note]').textContent.includes('1 张') && q('[data-source-note]').textContent.includes('切回本机') && q('[data-op=train]').disabled",
    )
    bc.viewport(c, 390, 844)
    check(
        "窄屏自动列表",
        "q('.wb-images').classList.contains('ts-list') && !q('#ts-links').getClientRects().length",
    )
    click("[data-studio-nav]")
    check("窄屏模型导航展开", "q('#ts-links').getClientRects().length>0")
    click("[data-studio-nav]")
    js(
        """window.reachable=s=>{const el=q(s),r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}"""
    )
    for width, height in [(390, 844), (320, 568), (820, 1180)]:
        bc.viewport(c, width, height)
        click(".ts-jumps [data-ts-jump=controls]")
        check(
            f"{width} 参数入口可点",
            "reachable('.ls-controls [data-ts-jump=library]') && reachable('[name=name]')",
        )
        click(".ls-controls [data-ts-jump=library]")
        check(
            f"{width} 返回选图可点",
            "reachable('[data-set=save]') && reachable('[data-owner-filter]')",
        )
    bc.viewport(c, 1440, 900)
    js("setStage(3)")
    js(
        """(async()=>{const {api}=await import('/js/api.js');window.probes=0;api.comfyuiCheckpoints=async()=>{window.probes++;return {ok:false}};})()"""
    )
    click(final + " [data-op=use]")
    check(
        "多实例先明确选择",
        "q('[data-trial-node]').value==='' && q('#wb-note').textContent.includes('请先选择') && !q('#job-modal') && !window.probes",
    )
    js("window.removed=null;window.breakLibrary=true;hit('[data-op=models]')")
    check("项目版本读取失败可重试", "q('[data-lora-list]')?.textContent.includes('重试')", 10)
    js("window.breakLibrary=false;hit('[data-lora-list]')")
    check(
        "打开同项目版本库",
        "q('[data-lora-list]').getAttribute('aria-expanded')==='true' && qa('[data-version]').length===3",
        10,
    )
    snap("项目版本库")
    click(f'[data-version="v{jid}-200"]')
    check(
        "返回已选检查点",
        f"q('{second}')?.hasAttribute('data-located') && q('{second} details').open",
        10,
    )
    click(second + " [data-op=job]")
    compare_id = s["cids"][1]
    compare_link = f'[data-mh-job="{compare_id}"][data-subpage="4"]'
    check("定位到对照作业", f"q('{compare_link}')?.getClientRects().length", 10)
    click(compare_link)
    check(
        "对照作业返回原档证据",
        f"q('{second}')?.hasAttribute('data-located') && q('{second} details').open",
        10,
    )
    check("无付费生成与页面异常", "!forbidden.length && !__errs.length")


MUTATIONS = [
    ("training-studio.js", "checkHint() ||", "false ||", "筛选不改变预检凭据"),
    ("training.js", "setCheck('预检失败 · 请重试');", "void 0;", "断网预检不能报告可提交"),
    ("training.js", "if(!valid() || revision!==checkRevision) return;\n        if(signature",
     "if(!valid()) return;\n        if(signature", "改回原数值也不接收旧预检"),
    ("training-queue.js", "Math.round(ratio*100)", "Math.round(ratio*10)", "进度关联到具体轮次"),
    (
        "training-queue.js",
        "const last=nodes.options.length>1?nodes.value:''",
        "const last=nodes.value",
        "多实例先明确选择",
    ),
    (
        "training-samples.js",
        "visible().filter(selected)",
        "rows().filter(selected)",
        "只批注可见训练图",
    ),
    (
        "training-samples.js",
        "const targets=()=>visible().filter(selected)",
        "const targets=()=>visible()",
        "留出不参加批量采样",
    ),
    (
        "training-samples.js",
        "if(hold.value&&used.has(hold.value))",
        "if(false)",
        "重复角度禁止保存",
    ),
    ("training-results.js", "if(lastPoints!==stamp)", "if(true)", "刷新保留对比节点"),
    ("training-queue.js", "(p.tier||'candidate')===scope", "true", "只显示正式检查点"),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.mutations:
        with tempfile.TemporaryDirectory(prefix="fv-lo-ra-") as folder:
            front = Path(folder) / "frontend"
            shutil.copytree(bc.mc.H.FRONTEND, front)
            MUTATIONS = [
                ("js/views/models/" + f, needle, bad, label) for f, needle, bad, label in MUTATIONS
            ]
            run(front, args.screenshots, mutations=True)
    else:
        run(args.before, args.screenshots, bool(args.before))
