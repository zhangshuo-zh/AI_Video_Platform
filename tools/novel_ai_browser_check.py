"""小说选段及 AI 预览。使用临时库、真实保存、模拟报价和回稿，禁止给生成接口发请求。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.blocked=[];
const priorFetch=window.fetch;
window.fetch=(input,options={})=>{
 const url=new URL(input.url||input,location.href);
 const method=options.method||input.method||'GET';
 if (url.origin!==location.origin || /\/ai-(?:options|jobs)/.test(url.pathname)
   || (method!=='GET' && /\/extract\/runs|\/asset-generations|\/api\/jobs/.test(url.pathname))){
   blocked.push(url.pathname);
   throw Error('验收不能访问生成接口或外部网络');
 }
 return priorFetch(input,options);
};
"""
)
PHRASE = "听，雾里有钟声。"
TITLE = "第七章 · 雾港来信"
NOVEL = f"""🌊 雾潮涌上堤岸，白塔忽明忽暗。
“{PHRASE}”
岑听澜没有回头。她守了一夜，掌心里那枚冰凉的钥匙，终于有了一点温度。
风吹散了潮声，一封密信正从灯罩底下慢慢滑落。
“{PHRASE}”"""
REPLY = "她举起灯，低声说：“仔细听，钟声从雾里来了。”"

SETUP = r"""(async()=>{
 const {api}=await import('/js/api.js');
 const {editor}=await import('/js/views/writing-state.js');
 const models=['local','cloud'].map((mode,i)=>({
   provider:i?'远程模拟':'本地模拟',model:i?'cloud':'local',model_label:i?'创作 · 云端（模拟）':'写作 · 本地（模拟）',
   health_state:'ok',execution_mode:mode,source:'模拟报价',unit:'million_token',
   currency:'CNY',unit_price_micros:9000000,health_detail:'模拟可用'
 }));
 const content=api.docContent;
 window.sim={options:[], submissions:[], queries:[], writes:[], editor};
 api.docContent=async(id)=>sim.changed?{version:'newer'}:content(id);
 api.docAiOptions=async(id,p)=>{
   sim.options.push(p);
   if(sim.holdQuote){sim.holdQuote=false;await new Promise(r=>sim.releaseQuote=r)}
   if(sim.offline){sim.offline=false;throw Error('模拟报价失败')}
   return {...models[p.model==='cloud'?1:0],available_models:models,estimated_quantity:0.01,
     max_tokens:1000,chars:Array.from(p.selection_text||q('#doc-text').value).length,
     context_chars:100*p.asset_ids.length+200*p.ref_doc_ids.length,default_affix_count:1,
     available_assets:sim.many?Array.from({length:52},(_,i)=>({
        id:i+1,name:'灯塔道具'+(i+1),kind_label:'道具',is_linked:i<49,
     })):[{id:11,name:'岑听澜',kind_label:'角色'},{id:12,name:'青铜灯',kind_label:'道具'}]};
 };
 api.docAiSubmit=async(id,p)=>{
   sim.submissions.push(p);
   if(sim.lost){sim.lost=false;throw Error('模拟响应中断')}
   if(sim.holdSubmit){sim.holdSubmit=false;await new Promise(r=>sim.releaseSubmit=r)}
   sim.job={job_id:100+sim.submissions.length,status:'queued',operation:p.operation,
     selection_start:p.start,selection_end:p.end,base_version:editor.draftVersion,
     apply_mode:p.operation==='continue'?'append':p.scope==='selection'?'replace_selection':'replace_document'};
   return sim.job;
 };
 api.docAiJob=async(id,jobId)=>{
   sim.queries.push([id,jobId]);
   if(sim.lostPoll){sim.lostPoll=false;throw Error('模拟查询中断')}
   if(sim.holdPoll){sim.holdPoll=false;await new Promise(r=>sim.releasePoll=r)}
   const p=sim.submissions.at(-1);
   const text=sim.job.operation==='scriptify'?'外景 · 雾港 · 黎明\n岑听澜（低声） 听，雾里有钟声。':sim.reply;
   return {...sim.job,status:'succeeded',content:text,can_apply:true,
     current_version:sim.conflict?'newer':sim.job.base_version,
     diff:'- '+(p.selection_text||editor.draft)+'\n+ '+text,applied_chars:editor.draft.length+text.length-p.selection_text.length};
 };
 api.docAiApply=async(id,jobId,body)=>{
   sim.writes.push([id,jobId,body]);
   if(sim.locked){sim.locked=false;throw Object.assign(Error('模拟持锁'),{status:423})}
   if(sim.holdWrite){sim.holdWrite=false;await new Promise(r=>sim.releaseWrite=r)}
   sim.completed=true;
   return body?.mode==='save_as_script'?{created_doc_id:2,created_doc_title:body.title}:{git_commit:'12345678'};
 };
})()"""

FITS = """(()=>{
 const body=q('#ai-body'), actions=q('#ai-actions');
 const buttons=[...actions.querySelectorAll('button')], box=actions.getBoundingClientRect();
 return body.clientWidth>0 && body.scrollWidth<=body.clientWidth+1 && body.clientHeight>60 &&
   actions.scrollWidth<=actions.clientWidth+1 && box.bottom<=innerHeight+1 &&
   buttons.length>0 && buttons.every(el=>{
     const r=el.getBoundingClientRect(), top=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
     return r.left>=0 && r.right<=innerWidth+1 && r.top>=0 && r.height>=28 && el.contains(top);
   });
})()"""


def seed(token):
    import services

    pid = bc.api("/api/projects", token, "POST", {"name": "雾港纪事"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "白塔来信"})[
        "id"
    ]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    for i, (ep, kind, title, text) in enumerate(
        [
            (eid, "novel", TITLE, NOVEL),
            (eid, "script", TITLE + "（剧本）", "第一场，白塔下。"),
            (None, "script", "系列圣经", "风中的钟声来自旧港。"),
            (eid, "script", "第二稿", "白塔的门半掩着。"),
        ],
        start=1,
    ):
        doc = services.create_document(pid, ep, kind, title, text, "验收")
        assert doc["row"]["id"] == i


def exercise(frontend=None, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def test(label, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                bc.capture(c, shots, "ai-failure", delay=100)
                raise AssertionError(
                    (
                        label,
                        js("""[location.hash,__errs,window.blocked,
                    q('#doc-editor-title')?.textContent,q('#ai-modal')?.innerText.slice(-350),
                    q('#ai-body')?.clientHeight,q('#ai-body')?.scrollWidth,q('#ai-body')?.clientWidth,
                    window.sim?.options.at(-1),window.sim?.queries]"""),
                    )
                )
            print("通过", label, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def select():
            js(f"""(()=>{{const ta=q('#doc-text'), p={json.dumps(PHRASE)}, i=ta.value.lastIndexOf(p);
               ta.focus();ta.setSelectionRange(i,i+p.length);ta.dispatchEvent(new Event('select'))}})()""")

        def size(w, h, theme):
            lib.size(c, w, h, theme)
            test(f"弹窗 {w}×{h} {theme} 内容和操作可达", FITS)

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#writing/0")
        test(
            "原文章节已载入",
            f"q('#doc-text')?.value.includes({json.dumps(PHRASE)}) && q('#doc-ai')",
            12,
        )
        js(SETUP)
        js("sim.reply=" + json.dumps(REPLY))
        select()
        js("sim.offline=true")
        click("#doc-ai")
        test(
            "报价失败禁用提交",
            "q('#ai-price')?.innerText.includes('模拟报价失败') && q('#ai-submit').disabled",
        )
        click("#ai-refresh")
        test(
            "同窗重取报价并恢复资产",
            "q('[data-ai-asset=\"11\"]')?.checked && !q('#ai-submit').disabled",
        )
        pos = NOVEL.rindex(PHRASE)
        test(
            "重复句按码点定位",
            f"sim.options.at(-1).start==={pos} && sim.options.at(-1).end==={pos + len(PHRASE)} && q('#ai-source').textContent==={json.dumps(PHRASE)}",
        )
        test(
            "选段原句展开可见",
            "q('#ai-source-detail').open && visible(q('#ai-source'))",
        )
        click('[data-ai-op="continue"]')
        test(
            "续写使用整篇与共用参考",
            "sim.options.at(-1).scope==='document' && sim.options.at(-1).selection_text==='' && sim.options.at(-1).ref_doc_ids.join()==='3' && q('[data-ai-scope=selection]').disabled",
        )
        click('[data-ai-op="polish"]')
        test(
            "回到润色恢复选段",
            "sim.options.at(-1).scope==='selection' && !sim.options.at(-1).ref_doc_ids.length",
        )
        js(
            """q('#ai-instruction').value='保留风与钟声，人物的语气再轻一些。';q('#ai-instruction').dispatchEvent(new Event('input'))"""
        )
        click('[data-ai-model="cloud"]')
        test(
            "云端未确认不可提交",
            "!q('#ai-confirm').disabled && q('#ai-submit').disabled",
        )
        click("#ai-confirm")
        js("sim.holdQuote=true")
        click('[data-ai-asset="12"]')
        test(
            "更改资产撤销旧确认",
            "!q('#ai-confirm').checked && q('#ai-submit').disabled && sim.releaseQuote",
        )
        click('[data-ai-ref-doc="3"]')
        test(
            "新报价先生效",
            "!q('#ai-confirm').disabled && q('#ai-ctx-summary').innerText.includes('400')",
        )
        js("sim.releaseQuote()")
        test(
            "晚到的报价不覆盖当前参考",
            "q('#ai-ctx-summary').innerText.includes('400') && q('#ai-instruction').value.includes('风与钟声')",
        )
        click('[data-ai-ref-doc="2"]')
        test(
            "限制为两篇参考",
            "q('[data-ai-ref-doc=\"4\"]').disabled && !q('[data-ai-ref-doc=\"3\"]').disabled",
        )
        for dims in [
            (1440, 900, "day"),
            (820, 1180, "night"),
            (390, 844, "day"),
            (320, 568, "night"),
            (1280, 800, "day"),
        ]:
            size(*dims)
        bc.capture(c, shots, "ai-form")
        js("sim.changed=true")
        click("#ai-confirm")
        click("#ai-submit")
        test(
            "提交前发现原稿变化",
            "q('#ai-error').textContent.includes('正文已变化') && sim.submissions.length===0",
        )
        js("sim.changed=false;sim.lost=true")
        click("#ai-confirm")
        click("#ai-submit")
        test(
            "断网保留要求并重置确认",
            "q('#ai-error').textContent.includes('模拟响应中断') && q('#ai-instruction').value.includes('钟声') && !q('#ai-confirm').checked",
        )
        js("sim.holdSubmit=true;sim.lostPoll=true")
        click("#ai-confirm")
        click("#ai-submit")
        click("#ai-submit")
        test(
            "重试沿用提交标识且双击只发一次",
            "sim.releaseSubmit && sim.submissions.length===2 && sim.submissions[0].idempotency_key && sim.submissions[1].idempotency_key===sim.submissions[0].idempotency_key && sim.submissions[1].estimate.quantity===0.01 && sim.submissions[1].user_confirmed_cloud && sim.submissions[1].ref_doc_ids.length===2 && sim.submissions[1].asset_ids.length===2",
        )
        js("sim.releaseSubmit()")
        test("轮询失败可重新查询", "q('#ai-poll-retry') && sim.queries.length===1")
        click("#ai-poll-retry")
        test(
            "只查同一任务且回稿不写入",
            f"q('#ai-compare') && sim.submissions.length===2 && sim.queries.length===2 && sim.queries[0].join()===sim.queries[1].join() && sim.writes.length===0 && q('#ai-compare .rewrite-copy').textContent==={json.dumps(PHRASE)} && q('#ai-compare').innerText.includes(sim.reply) && q('#ai-diff').textContent.includes(sim.reply) && !q('#doc-text').value.includes(sim.reply)",
        )
        for dims in [(390, 844, "night"), (320, 568, "day"), (1440, 900, "night")]:
            size(*dims)
            if dims[0] != 320:
                bc.capture(c, shots, "ai-preview-" + str(dims[0]))
        click("#ai-again")
        test(
            "调整要求保留设置但不保留授权",
            "q('#ai-instruction')?.value.includes('钟声') && q('[data-ai-asset=\"12\"]').checked && !q('#ai-confirm').checked",
        )
        click('[data-ai-model="local"]')
        test(
            "切回本地无需云端授权",
            "!q('#ai-submit').disabled && q('#ai-confirm-wrap').hidden",
        )
        js("sim.conflict=true")
        click("#ai-submit")
        test(
            "接收回稿时版本变化禁止写回",
            "q('#ai-compare') && !q('#ai-apply') && q('#ai-copy-result') && sim.submissions.at(-1).estimate===null && !sim.submissions.at(-1).user_confirmed_cloud",
        )
        click("#ai-close")
        js("sim.many=true")
        click("#doc-ai")
        test(
            "大列表禁用超限全选",
            "q('[data-ai-assets-all]')?.disabled && sim.options.at(-1).asset_ids.length===49",
        )
        js("""(()=>{const list=q('#ai-ctx-assets .ai-ref-list'), last=q('[data-ai-asset="52"]');
           list.scrollTop=list.scrollHeight;last.focus();last.click()})()""")
        test(
            "勾选后报价不重置滚动和焦点",
            """q('#ai-ctx-assets .ai-ref-list').scrollTop>0 &&
          document.activeElement===q('[data-ai-asset="52"]') && q('[data-ai-asset="51"]').disabled &&
          sim.options.at(-1).asset_ids.length===50""",
        )
        click("#ai-cancel")
        js("sim.many=false")
        js("""sim.conflict=false;sim.initial=sim.editor.draftVersion;
           q('#doc-text').value+='\\n灯，亮了。';q('#doc-text').dispatchEvent(new Event('input',{bubbles:true}))""")
        select()
        click("#doc-ai")
        test(
            "有草稿时明确先保存",
            "visible(q('[data-d-ok]')) && q('[data-d-ok]').textContent.includes('保存') && q('#ai-modal').hidden",
        )
        click("[data-d-cancel]")
        test(
            "取消保留草稿",
            "q('#ai-modal').hidden && sim.editor.dirty && sim.editor.draftVersion===sim.initial && q('#doc-text').value.endsWith('灯，亮了。')",
        )
        select()
        click("#doc-ai")
        click("[data-d-ok]")
        test(
            "真实保存后再打开且保留选段",
            f"!q('#ai-modal').hidden && !q('#ai-submit')?.disabled && !sim.editor.dirty && sim.editor.draftVersion!==sim.initial && q('#ai-source').textContent==={json.dumps(PHRASE)}",
        )
        saved = bc.api("/api/documents/1/content", token)
        assert saved["content"].rstrip().endswith("灯，亮了。")
        js("sim.holdPoll=true")
        click("#ai-submit")
        test("等待上一条回稿", "sim.releasePoll && q('#ai-close')")
        click("#ai-close")
        select()
        click("#doc-ai")
        js("sim.releasePoll()")
        test(
            "旧窗口回稿不能覆盖新窗口",
            "!q('#ai-modal').hidden && visible(q('#ai-submit')) && !q('#ai-compare')",
        )
        click('[data-ai-op="scriptify"]')
        click("#ai-submit")
        test(
            "剧本化可另存并沿用标题",
            f"q('#ai-script-title')?.value==={json.dumps(TITLE + '（剧本）')} && q('#ai-save-script')",
        )
        size(320, 568, "night")
        size(1440, 900, "day")
        bc.capture(c, shots, "ai-script")
        js("sim.holdWrite=true")
        click("#ai-save-script")
        click("#ai-save-script")
        test(
            "另存期间禁止重复操作",
            "sim.releaseWrite && sim.writes.length===1 && sim.writes[0][0]===1 && sim.writes[0][2].mode==='save_as_script' && q('#ai-apply').disabled",
        )
        js("sim.releaseWrite()")
        test(
            "落到目标剧本",
            "q('#doc-text')?.dataset.focusKey==='2' && q('#doc-text').value.includes('第一场') && q('#doc-ai')",
        )
        test(
            "另存保留原章与版本",
            "q('[data-return-novel]') && q('.novel-script-return').innerText.includes('第七章') && q('.novel-script-return').innerText.includes(sim.job.base_version.replace(/^sha256:/,'').slice(0,8))",
        )
        assert saved["content"] == bc.api("/api/documents/1/content", token)["content"]
        click("#doc-ai")
        test("共享剧本也能预览", "!q('#ai-modal').hidden && visible(q('#ai-submit'))")
        click("#ai-submit")
        test(
            "整篇操作清楚标示替换范围",
            "q('#ai-apply')?.textContent.includes('替换全文')",
        )
        js("sim.locked=true")
        click("#ai-apply")
        test(
            "遇锁不丢回稿可重试",
            "q('#ai-error').textContent.includes('模拟持锁') && visible(q('#ai-apply')) && q('#ai-compare')",
        )
        js("sim.completed=false;sim.releaseWrite=null;sim.holdWrite=true")
        click("#ai-apply")
        test(
            "写回时单次请求",
            "sim.releaseWrite && sim.writes.length===3 && q('#ai-close').disabled",
        )
        js(
            """(async()=>{const {gotoEntry}=await import('/js/goto.js');gotoEntry({module:'writing',sub:0,param:1})})()"""
        )
        test(
            "切回原章以模拟跨稿回包",
            "q('#doc-text')?.dataset.focusKey==='1' && q('#doc-text').value.includes('灯，亮了。')",
        )
        # 强制刷新后本地草稿能自动恢复，只比文本会漏掉中途丢失光标和编辑会话的回归。
        js("""sim.textarea=q('#doc-text');sim.textarea.value+='新草稿';
             sim.textarea.dispatchEvent(new Event('input',{bubbles:true}));
             sim.refreshes=0;window.addEventListener('app:refresh',()=>sim.refreshes++);
             sim.releaseWrite();setTimeout(()=>sim.settled=true,0)""")
        test(
            "旧稿写入完成不清空新稿",
            "sim.settled && sim.completed && !sim.refreshes && sim.textarea===q('#doc-text') && sim.editor.dirty && sim.editor.draftFor===1 && sim.editor.draft.endsWith('新草稿')",
        )
        test("无生成接口调用与浏览器异常", "!blocked.length && !__errs.length")


MUTATIONS = [
    (
        "const start = points(source.slice(0, offset));",
        "const start = offset;",
        "重复句按码点定位",
    ),
    (
        "  root.querySelector('#ai-confirm').checked = false;\n  root.querySelector('#ai-error')",
        "  root.querySelector('#ai-error')",
        "更改资产撤销旧确认",
    ),
    ("current.version !== owner.version", "false", "提交前发现原稿变化"),
    ("data.current_version !== owner.version", "false", "接收回稿时版本变化禁止写回"),
    (
        "    if (!active(owner)) return;\n    if (!unchanged(owner)) {",
        "    if (false) {",
        "旧稿写入完成不清空新稿",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        src, bad, label = MUTATIONS[args.case]
        with bc.mutated_frontend("js/views/writing-rewrite.js", src, bad) as front:
            try:
                exercise(frontend=front)
            except AssertionError as err:
                if not err.args or err.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("漏拦 " + label)
    else:
        if args.mutations:
            for case in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(case)], check=True
                )
        exercise(shots=args.screenshots)
