"""实际页面验证模型规格、报价和确认范围。隔离空库，云端提交由浏览器内记录器接收。"""
from __future__ import annotations

import argparse

import production_browser_check as bc
from platform_ui_browser_check import key

MUTATIONS = {
    "views": ("views/asset-image-quote.js", "model_code, values)", "model_code, params[0])", "不同视角逐张计价"),
    "model": ("model-submission.js", "option.models?.find(m => m.code === code)", "option.models?.[0]", "精确匹配"),
    "stale": ("views/asset-batch-draw.js", "plan.key !== pendingKey || plan.error", "plan.error", "拒绝过期确认"),
    "track": ("views/asset-studio.js", 'if (panel) panel.innerHTML = costPanel(which, d);',
              "if (panel) panel.title = which;", "仅撤销图像确认"),
    "price": ("job-quote.js", "control('confirm').checked = false;", "/* 旧确认 */", "改价撤销确认"),
}

SETUP = r"""(async()=>{
  const {api}=await import('/js/api.js');
  const {renderJobQuote}=await import('/js/job-quote.js');
  const m=await import('/js/model-submission.js');
  const {imageQuoteControl}=await import('/js/views/asset-image-quote.js');
  const price=(unit,amount_micros,when={},currency='CNY')=>({
    label:'测试档',unit,amount_micros,when,currency,default_quantity:1,source:'隔离清单'
  });
  const wrong={code:'wrong',prices:[price('image',9999999)]};
  const option=(capability,provider,model,prices,params=[])=>({
    capability,provider,model,backend:'cloud',health_state:'ok',adapter_label:provider,
    models:[wrong,{code:model,prices,params}]
  });
  const img=option('image','gemini','main',[price('image',300000),price('image',450000,{width:1024})],
    [{name:'width',type:'int',min:512,max:2048,multiple_of:8,default:768}]);
  const lead=option('image','gemini','lead',[price('image',200000,{},'USD')]);
  const noPrice=option('image','gemini','missing',[]);
  const txt=option('text','chatgpt','text',[price('request',20000)]);
  const v=option('video','vendor','video',[price('second',600000),price('second',1000000,{resolution:'1080P'})]);
  window.pick=(s,value,event='change')=>{
    const el=q(s); el.value=value;el.dispatchEvent(new Event(event,{bubbles:true}));
  };
  const host=document.createElement('section');
  host.innerHTML='<input id="jm-capability" value="video"><div id="jm-cost-label"></div><div id="jm-cost"></div>';
  renderJobQuote(host,true,v,{resolution:'1080P',duration:7});
  const field=name=>host.querySelector('#jm-'+name);
  const exact=field('estimate').textContent==='¥7.00' && !m.imageEstimate([noPrice],'cloud','gemini','missing');
  field('confirm').checked=true;field('price').value='.000001';
  field('price').dispatchEvent(new Event('input'));
  const reset=!field('confirm').checked && field('estimate').textContent==='¥0.000007';
  field('price').value='.1234567';
  const strict=!m.formEstimate(host) && !!m.paramError(m.modelSpec(img),{width:768.5})
    && !!m.paramError(m.modelSpec(img),{width:769})
    && !m.catalogQuote({prices:[price('image',1),price('image',2)]})
    && m.estimateMicros({quantity:.5,unit_price_micros:1})===1;
  const button=document.createElement('button'), output=document.createElement('p');
  const select=document.createElement('select');
  select.add(new Option('main','cloud|gemini|main'));
  const inputs=[{width:768},{width:1024}];
  const views=imageQuoteControl(button,output,select,(...args)=>m.imageEstimate([img],...args),()=>inputs);
  views.update();
  const preview=output.textContent.includes('¥0.75') && button.textContent.includes('确认云端费用');
  inputs[0].width=1024;
  const stale=!views.take();
  const perView=preview && stale && views.take()?.every(e=>e.unit_price_micros===450000) && !views.take();
  window.trace={draw:0,created:0,steps:[],studio:[],exact,reset,strict,perView};
  api.providerOptions=async()=>[txt,img,lead,noPrice];
  api.assetRandomCharacter=async()=>{trace.draw++;return {name:'临时道具',summary:'隔离测试'}};
  api.createAsset=async()=>({id:++trace.created});
  api.enqueueAssetGeneration=async(pid,aid,body)=>trace.steps.push(body.steps);
  api.assetGenerationSubmit=(_,body)=>{trace.studio.push(body);return new Promise(()=>{})};
})()"""


def check(frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        def expect(expr, label):
            assert bc.wait_for(c, f"Boolean({expr})", 5), (label, c.eval("""[location.hash,window.__errs,
                q('#bd-summary')?.textContent, q('#bd-cloud-confirm-text')?.textContent,
                q('#as-notice')?.textContent, q('[data-quote=image]')?.textContent,
                window.trace?.draw,window.trace?.studio?.length,document.body.innerText.slice(-350)]"""))
            print("通过 ·", label, flush=True)

        pid = bc.api("/api/projects", token, "POST", {"name": "报价验收"})["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid})
        bc.viewport(c, 1440, 960)
        bc.mc.go(c, bc.BASE + "/#assets/0")
        expect("q('#btn-batch-draw')", "资产库入口")
        c.eval(SETUP)
        expect("trace.exact", "精确匹配型号、分辨率和七秒报价")
        expect("trace.perView", "不同视角逐张计价，改参须重新确认")
        expect("trace.strict", "小数、步长、微单位舍入及同档歧义")
        expect("trace.reset", "改价撤销确认，微额费用不显示为零")
        c.eval("q('#btn-batch-draw').click()")
        expect("q('.bd-dialog[open] #bd-start')", "打开批量抽卡")
        c.eval("""pick('#bd-cnt-char',0);pick('#bd-cnt-scene',0);pick('#bd-cnt-prop',1);
                  pick('#bd-main-model','cloud|gemini|missing')""")
        expect("q('#bd-start').disabled && q('#bd-summary').textContent.includes('单张清单价') && !trace.draw",
               "缺价在随机设定和建档前拦截")
        c.eval("pick('#bd-main-model','cloud|gemini|main')")
        c.eval("""const engine=q('#bd-lead-model').closest('.emp-pair').querySelector('select.emp-engine');
                  engine.value='cloud|gemini';engine.dispatchEvent(new Event('change',{bubbles:true}));
                  pick('#bd-lead-model','cloud|gemini|lead');q('#bd-start').click()""")
        expect("""q('#bd-cloud-confirm').style.display==='flex'
               && !q('#bd-cloud-confirm-text').textContent.includes('main')
               && q('#bd-cloud-confirm-text').textContent.includes('$0.20')""", "仅首图不计主力价")
        expect("document.activeElement===q('#bd-cloud-no')", "批量抽卡费用默认取消")
        key(c, "Enter")
        expect("!trace.draw && q('#bd-cloud-confirm').style.display==='none' && document.activeElement===q('#bd-start')",
               "回车取消费用并回焦，零提交")
        c.eval("q('#bd-start').click()")
        expect("document.activeElement===q('#bd-cloud-no')", "二次报价仍默认取消")
        c.eval("q('#bd-cnt-prop').value=2;q('#bd-cloud-yes').click()")
        expect("!trace.draw && q('#bd-summary').textContent.includes('重新核对')", "拒绝过期确认")
        c.eval("pick('#bd-mode','full');q('#bd-start').click()")
        expect("""q('#bd-cloud-confirm-text').textContent.includes('生图 4 次')
               && q('#bd-cloud-confirm-text').textContent.includes('$0.40')""", "文字与两种图像模型分币种汇总")
        c.eval("q('#bd-cloud-yes').click();q('#bd-cloud-yes').click()")
        expect("""trace.draw===2 && trace.created===2 && trace.steps.length===2 && trace.steps.every(s=>
          s.length===3 && s[0].estimate.currency==='USD' && s[0].model_code==='lead'
          && s.slice(1).every(x=>x.model_code==='main' && x.estimate.currency==='CNY'
            && x.estimate.unit_price_micros===(x.params.width===1024?450000:300000))
          && s.every(x=>x.user_confirmed_cloud))""", "两件道具各三步，重复点击无多余提交")
        c.eval("q('#bd-cancel').click();location.hash='#assets/1'")
        expect("""q('[data-track="text|cloud"]')""", "资产创作入口")
        for track, value in [("text", "chatgpt|text"), ("image", "gemini|main")]:
            c.eval(f"""q('[data-as-tab="{track}"]').click();q('[data-track="{track}|cloud"]').click()""")
            expect(f"""q('[data-slot={track}] option[value="{value}"]')""", f"{track} 模型可选")
            c.eval(f"pick('[data-slot={track}]','{value}')")
            expect(f"q('[data-cloud-confirm={track}]')", f"{track} 有独立报价")
        c.eval("""q('[data-cloud-confirm=text]').click();q('[data-cloud-confirm=image]').click();
               pick('#as-img-prompt','铜罗盘','input');pick('#as-p-image-width',1024,'input')""")
        expect("""q('[data-cloud-confirm=text]').checked && !q('[data-cloud-confirm=image]').checked
            && q('[data-quote=image]').textContent.includes('¥0.45')""", "仅撤销图像确认，切到宽度 1024 的价格")
        c.eval("q('#as-gen-image').click()")
        expect("!trace.studio.length && q('#as-notice').textContent.includes('确认')", "文字确认不能提交图像")
        c.eval("q('[data-cloud-confirm=image]').click();q('#as-gen-image').click();q('#as-gen-image').click()")
        expect("""trace.studio.length===1 && trace.studio[0].estimate.unit_price_micros===450000
            && trace.studio[0].user_confirmed_cloud && !q('[data-cloud-confirm=image]').checked
            && !window.__errs?.length""", "确认仅使用一次，报价与实际参数一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    mutation = parser.parse_args().mutation
    if mutation:
        path, old, new, expected = MUTATIONS[mutation]
        with bc.mutated_frontend("js/" + path, old, new) as changed:
            try:
                check(changed)
            except AssertionError as error:
                assert expected in str(error), error
                print("已拦截 ·", expected)
            else:
                raise AssertionError("未拦截变异 " + mutation)
    else:
        check()
