"""资产批量抽卡隔离回归。浏览器内模拟实例、权重、报价与全部写操作，不访问引擎。"""

import argparse
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import production_browser_check as bc

RECORD = (
    bc.FORM_RECORDER
    + r"""
window.blocked = [];
const fetchLocal = window.fetch.bind(window);
window.fetch = async (input, init) => {
  const {origin,pathname:path} = new URL(input.url || input, location.href);
  if (origin !== location.origin || /comfyui|probe|enqueue|generation|random-character/i.test(path)
      || (window.drawTest && (init?.method || input.method || 'GET') !== 'GET')) {
    blocked.push(path); throw Error('禁止探测与写入');
  }
  return fetchLocal(input, init);
};
"""
)

SETUP = r"""
(async()=>{
  const {api}=await import('/js/api.js');
  const option=(capability,provider,model,backend='local')=>({
    capability,provider,model,backend,health_state:'ok',adapter_label:provider,
    models:[{code:model,params:[],prices:[{unit:'request',label:'测试',amount_micros:20000,
      when:{},currency:'CNY',default_quantity:1,source:'隔离清单'}]}]
  });
  window.drawTest=true;
  localStorage.removeItem('anim_model_choice_asset_batch_main_img');
  localStorage.setItem('avp.comfyui.lora',window.noCustom?'':'l1');
  window.trace={drafts:0,created:0,jobs:[],calls:[]};
  window.waiting=new Map();
  window.pick=(s,v)=>{
    const el=typeof s==='string'? q('#bd-'+s):s;
    el.value=v;
    if(el.value!==String(v)) throw Error('没有选项 '+v);
    el.dispatchEvent(new Event('change',{bubbles:true}));
  };
  window.engine=(side,key)=>pick(q('#bd-'+side+'-model').closest('.emp-pair').querySelector('.emp-engine'),key);
  window.finish=async(id,ok=true)=>{
    if(!waiting.has(id)) throw Error('没有请求 '+id);
    waiting.get(id)(id===null?{ok}:{ok,checkpoints:['c'+id,'alt'+id],loras:['l'+id],loras_probed:true});
    waiting.delete(id);
    await new Promise(requestAnimationFrame);
  };
  window.start=q.bind(null,'#bd-start');
  window.quoted=()=>q('#bd-cloud-confirm').style.display==='flex';
  window.summary=()=>q('#bd-summary').textContent;
  window.matches=(side,id)=>{
    const ckpt=q('#bd-'+side+'-ckpt'),lora=q('#bd-'+side+'-lora');
    return q('#bd-'+side+'-inst').value===String(id) && !ckpt.disabled && !lora.disabled
      && ckpt.value==='c'+id && [...ckpt.options].every(o=>!/^c\d+$/.test(o.value)||o.value==='c'+id)
      && [...lora.options].filter(o=>/^l\d+$/.test(o.value)).map(o=>o.value).join()==='l'+id;
  };
  window.locked=side=>['ckpt','lora'].every(key=>{
    const el=q('#bd-'+side+'-'+key);
    return el.disabled && el.value==='' && ![...el.options].some(o=>o.value);
  });
  api.providerOptions=async()=>[option('text','chatgpt','text','cloud'),option('image','comfyui','image'),
    option('image','comfyui','other'),option('image','local_image','other')];
  api.comfyuiInstances=async()=>window.noCustom?[]:[1,2,3,4,5,6,7].map(id=>({id,display_name:'节点'+id}));
  api.comfyuiCheckpoints=id=>new Promise(resolve=>{trace.calls.push(id);waiting.set(id,resolve)});
  api.assetRandomCharacter=async()=>{trace.drafts++;return {name:'道具'}};
  api.createAsset=async()=>({id:++trace.created,name:'道具'});
  api.enqueueAssetGeneration=async(_,id,body)=>trace.jobs.push(body.steps);
  q('#btn-batch-draw').click();
})()
"""


def expect(c, expr, label):
    if c.eval("Boolean(" + expr + ")") is not True:
        print(
            "FAIL",
            label,
            expr,
            c.eval("""[window.__errs,blocked,trace,summary(),quoted(),start().disabled,
          qa('.bd-comfy-grid select').map(el=>[el.id,el.value,el.disabled,[...el.options].map(o=>o.value)])]"""),
        )
        raise AssertionError(label)
    print("PASS", label)


def launch(c, case, custom=True):
    c.cmd("Page.navigate", url=bc.BASE + f"/?draw={case}#assets/0")
    assert bc.wait_for(
        c, f"Boolean(location.search==='?draw={case}'&&window.q&&q('#btn-batch-draw'))"
    )
    c.eval("window.noCustom=" + str(not custom).lower() + ";" + SETUP)
    assert bc.wait_for(c, "Boolean(window.waiting?.size)")
    c.eval(
        "pick('cnt-char',0);pick('cnt-scene',0);pick('cnt-prop',1);pick('mode','full')"
    )


def check(c):
    js = c.eval
    js("finish(1)")
    js("pick('main-lora','l1');start().click()")
    expect(c, "quoted() && matches('main',1)", "首个实例可核价")
    js("""pick('main-inst',2);window.resetPending=locked('main') && start().disabled && !quoted();
          pick('main-inst',3);window.secondLocked=locked('main') && start().disabled;
          start().dispatchEvent(new Event('click')); window.denied=!quoted() && !trace.drafts;finish(3)""")
    js("finish(2)")
    expect(
        c,
        "matches('main',3) && !start().disabled && summary().includes('3 条生图')",
        "旧主力回执不能污染当前权重与 LoRA",
    )
    expect(c, "resetPending && secondLocked", "切换立即清空并锁定选择，撤销旧确认")
    expect(c, "denied && !quoted()", "等待中绕过禁用按钮也不能核价")
    js(
        "pick('main-ckpt','alt3');pick('main-lora','l3');pick('main-model','local|comfyui|other');new Promise(requestAnimationFrame)"
    )
    expect(
        c,
        "q('#bd-main-ckpt').value==='alt3' && q('#bd-main-lora').value==='l3' && !start().disabled",
        "同实例换模型保留有效选择",
    )
    js("""engine('lead','local|comfyui');pick('lead-inst',4);pick('lead-inst',5);
          pick('main-inst',6);finish(5)""")
    js("finish(4,false)")
    expect(
        c,
        "matches('lead',5) && locked('main') && start().disabled && summary().includes('主力')",
        "首卡独立接收新清单，迟到失败无效，主力仍等待",
    )
    js("finish(6,false)")
    expect(
        c,
        """locked('main') && start().disabled && summary().includes('重试')
           && visible(q('#bd-main-comfy button')) && matches('lead',5)""",
        "显式实例失败锁定提交并可重试",
    )
    js("pick('mode','single')")
    expect(
        c,
        "!start().disabled && summary().includes('1 条生图')",
        "独立首卡试抽不受闲置主力阻塞",
    )
    js(
        "pick('cnt-char',1);q('#bd-with-exprs').click();q('[data-bd-expr=smile]').click()"
    )
    expect(c, "start().disabled && summary().includes('主力')", "角色差分仍需主力")
    js("pick('cnt-char',0);pick('mode','full');q('#bd-main-comfy button').click()")
    expect(c, "waiting.has(6) && start().disabled && !trace.drafts", "重试绕过失败缓存")
    js("finish(6)")
    expect(
        c,
        "matches('main',6) && matches('lead',5) && !start().disabled && !visible(q('#bd-main-comfy button'))",
        "重试恢复并更新摘要",
    )
    js("q('#bd-lead-inst').value=1;start().click()")
    expect(
        c, "!quoted() && start().disabled && !trace.drafts", "无事件实例漂移也不能核价"
    )
    js("""q('#bd-lead-inst').value=5;pick('lead-lora','l5');pick('main-lora','l6');
          start().click();window.wasQuoted=quoted();pick('main-ckpt','alt6')""")
    expect(
        c,
        "wasQuoted && !quoted() && summary().includes('3 条生图')",
        "修改权重撤销费用确认并更新摘要",
    )
    js("start().click();q('#bd-cloud-yes').click();q('#bd-cloud-yes').click()")
    expect(
        c,
        """trace.drafts===1 && trace.created===1 && trace.jobs.length===1 && trace.jobs[0].length===3
      && trace.jobs[0].every((s,i)=>s.engine_instance_id===(i?6:5) && s.params.checkpoint===(i?'alt6':'c5')
        && s.params.lora===(i?'l6':'l5') && s.depends_on_first===!!i)
      && q('#bd-main-ckpt').value==='alt6' && q('#bd-main-lora').value==='l6'
      && summary().includes('本轮结束')""",
        "内存计划首卡与主力权重和 LoRA 精确匹配，重复确认仅一份，保留选择",
    )
    js("pick('lead-inst',7);engine('lead','');finish(7)")
    expect(
        c,
        "locked('lead') && !start().disabled && q('#bd-main-ckpt').value==='alt6'",
        "退出首卡引擎不被旧响应重新启用",
    )
    expect(
        c, "!blocked.length && !window.__errs.length", "无真实探测、提交或浏览器异常"
    )


def fallback(c):
    c.eval("finish(null,false)")
    c.eval("start().click();q('#bd-cloud-yes').click()")
    expect(
        c,
        """trace.jobs.length===1 && trace.jobs[0].length===3 && trace.jobs[0].every(s=>
      !s.engine_instance_id && !s.params.checkpoint && !s.params.lora) && !blocked.length && !window.__errs.length""",
        "无自定义实例沿用默认调度，不附加实例或权重",
    )


GUARD = (
    "current !== request || inst.value !== request.instance || modelSel.value !== model"
)
MUTATIONS = [
    (GUARD, "isLead && (" + GUARD + ")", "旧主力回执不能污染当前权重与 LoRA"),
    (
        GUARD,
        "!isLead && (" + GUARD + ")",
        "首卡独立接收新清单，迟到失败无效，主力仍等待",
    ),
    (
        "allComfyLoras(data).includes(saved)",
        "true",
        "旧主力回执不能污染当前权重与 LoRA",
    ),
    (
        "current?.data && current.instance === inst.value",
        "false",
        "同实例换模型保留有效选择",
    ),
    ("instanceId && !data.ok", "false", "显式实例失败锁定提交并可重试"),
    ("() => refresh(true)", "() => refresh(false)", "重试绕过失败缓存"),
    (
        "cntChar.valueAsNumber > 0 && selectedExprs().length > 0",
        "false",
        "角色差分仍需主力",
    ),
    ("current.instance !== inst.value", "false", "无事件实例漂移也不能核价"),
    ("totalAssets && instanceIssue", "false", "切换立即清空并锁定选择，撤销旧确认"),
    (
        "leadInstanceId: Number(leadComfy.inst.value)",
        "leadInstanceId: Number(mainComfy.inst.value)",
        "内存计划首卡与主力权重和 LoRA 精确匹配，重复确认仅一份，保留选择",
    ),
    (
        "instanceId && !data.ok",
        "!data.ok",
        "无自定义实例沿用默认调度，不附加实例或权重",
    ),
]


def mutations(c, front):
    path = front / "js/views/asset-batch-draw.js"
    source = path.read_text()
    for i, (old, new, reason) in enumerate(MUTATIONS):
        assert source.count(old) == 1, old
        try:
            path.write_text(source.replace(old, new))
            custom = not reason.startswith("无自定义实例")
            launch(c, "mutation" + str(i), custom=custom)
            (check if custom else fallback)(c)
        except AssertionError as error:
            if error.args != (reason,):
                raise
            print("PASS 定向验红", i + 1, reason)
        else:
            raise AssertionError("漏检 " + reason)
        finally:
            path.write_text(source)
    launch(c, "restored")
    check(c)
    print("PASS 恢复后复测")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mutations", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("验收要求开启断言")
    os.environ.update(FASTVIDEO_AUTO_START_WORKER="0")
    with tempfile.TemporaryDirectory() as temp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "web")
            if args.mutations
            else None
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            pid = bc.api("/api/projects", token, "POST", {"name": "隔离资产抽卡"})["id"]
            bc.api("/api/context", token, "PUT", {"project_id": pid})
            bc.viewport(c, 1440, 960)
            launch(c, "normal")
            check(c)
            launch(c, "default", custom=False)
            fallback(c)
            if args.mutations:
                mutations(c, front)


if __name__ == "__main__":
    main()
