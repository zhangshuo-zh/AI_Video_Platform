"""隔离库能力轨配置与引擎实例回归。真实保存配置，浏览器拦截并模拟实例、探测与门禁故障。"""

import argparse
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc


RECORD = (
    lib.RECORD
    + r"""
const sendEngine=window.fetch;
window.ops=[];
window.__errs=[];
addEventListener('error',e=>__errs.push(e.message));
addEventListener('unhandledrejection',e=>__errs.push(String(e.reason)));
window.detail=(cap,backend)=>row(cap,backend).nextElementSibling;
window.modelBody=null;
window.writes=[];
window.unknownWrites=[];
window.row=(cap,backend='local')=>q(`.mc-slot-table tr[data-cap="${cap}"][data-backend="${backend}"]`);
window.field=(cap,name,backend)=>row(cap,backend)?.querySelector(`[data-f="${name}"]`);
window.fire=(el,value,type='input')=>{el.value=value;el.dispatchEvent(new Event(type,{bubbles:true}))};
window.guarded=()=>!dispatchEvent(new Event('beforeunload',{cancelable:true}));
const sample=(id,name,host,gpu,health='ok',enabled=true)=>({
 id,display_name:name,engine_code:'comfyui',connection_type:'local_http',enabled,cloud_provider:host,
 gpu_name:gpu, vram_gb:id===11?24:32, hourly_price_micros:id===11?0:2300000,currency:'CNY',
 endpoint:'https://node-'+id+'.example.invalid',health_state:health,
 health_detail:health==='ok'?'最近探测成功':'服务未响应，检查端口与隧道',engine_model:'', secret_present:false,
 shared_secret_env:'',note:'',probe_unsupported:false,launch_ready:false, external_instance_id:'group-'+id
});
const instances=[sample(11,'本地预演','local','Apple M4'),sample(12,'渲染 A 组','autodl','RTX 5090','missing'),sample(13,'渲染 B 组','manual','RTX 4090','unknown',false)];
window.nodes=instances;
window.fetch=async(input,opts={})=>{
 const path=new URL(input.url||input,location.href).pathname, method=opts.method||'GET';
 const body=opts.body && typeof opts.body==='string'?JSON.parse(opts.body):{};
 if(path==='/api/engines' && method==='GET'){
   return Response.json({items:instances,service_engines:['comfyui','ollama','draw_things']});
 }
 if(path.startsWith('/api/engines')&&method!=='GET'){
   ops.push([method,path,body]);
   if(method==='POST'&&path==='/api/engines'){
     if(window.newMissing)return Response.json({});
     instances.push({...sample(20,'新的端点','manual','RTX 4090'),...body});
     return Response.json({id:20,warning:window.newWarning?'连接不通':''});
   }
   if(path.endsWith('/probe')){
     const id=Number(path.split('/').at(-2));
     if(id===11)return Response.json({detail:'连接中断'},{status:503});
     return Response.json({id,state:window.newOffline?'missing':'ok',detail:'测试探测'});
   }
   const id=Number(path.split('/').pop());
   if(method==='DELETE'){
     instances.splice(instances.findIndex(r=>r.id===id),1);
     return Response.json({removed:id});
   }
   if(method==='PATCH')Object.assign(instances.find(r=>r.id===id),body);
   return Response.json({id,enabled:body.enabled});
 }
 if(path==='/api/providers' && method==='PUT'){
   writes.push(body);
   if(window.rejectSave)return Response.json({detail:'版本冲突'},{status:409});
   if(window.holdSave)await new Promise(r=>window.releaseSave=r);
   if(window.mismatch){
      const current=await (await sendEngine('/api/providers')).json();
      const reply=current.map(r=>({...r,...body.find(m=>m.id===r.id)}));
      reply[2].model='concurrent-edit';
      return Response.json(reply);
   }
   return sendEngine(input,opts);
 }
 if(path==='/api/providers' && method==='GET'){
   const r=await sendEngine(input,opts),data=await r.json();
   const slot=data.find(s=>s.capability==='image'&&s.backend==='local');
   if(window.other){slot.model='another-model';slot.version='external';}
   if(slot.provider==='mflux')slot.validation={real_call:{state:'ok'},production_ready:true};
   return Response.json(data);
 }
 if(method!=='GET'&&path==='/api/providers/validate'&&window.fakeCheck){
   window.modelBody=body;
   return Response.json({state:'ok'});
 }
 if(method!=='GET'&&path==='/api/models/probe'&&window.fakeCheck)return Response.json({});
 if(method!=='GET'){unknownWrites.push(path);throw Error('禁止其他写入')}
 return sendEngine(input,opts);
};
"""
)


def seed(token):
    rows = bc.api("/api/providers", token)
    choices = {
        "text": ("ollama", "qwen3:8b"),
        "image": ("mflux", "flux1-schnell"),
        "video": ("fastmetal", "fastmetal-1.3b-qad"),
        "tts": ("voxcpm2", "voxcpm2"),
        "music": ("ace-step", "ace-step-1.5"),
    }
    payload = []
    for r in rows:
        provider, model = (
            choices[r["capability"]]
            if r["backend"] == "local"
            else {
                "image": ("gemini", "gemini-3.1-flash-image"),
                "video": ("wan", "wan2.7-t2v"),
            }.get(r["capability"], ("", ""))
        )
        payload.append(
            dict(
                id=r["id"],
                provider=provider,
                model=model,
                enabled=bool(provider),
                is_default=r["backend"]
                == ("cloud" if r["capability"] == "text" else "local"),
                seen_version=r["version"],
            )
        )
    return bc.api("/api/providers", token, "PUT", payload)


def exercise(c, token, folder, old, case):
    initial = seed(token)
    js = c.eval

    def check(label, expr):
        if (
            bc.wait_for(c, "Boolean(" + expr + ")", timeout=5 if case == "ok" else 1.4)
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js(
                        '[location.hash,window.__errs,window.unknownWrites,q("#view-root")?.innerText.slice(0,110)]'
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(css):
        res = c.cmd(
            "Runtime.evaluate", expression=f"q('{css}').click()", userGesture=True
        )
        assert "exceptionDetails" not in res, css

    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?enginetest={case}#models/1")
    lib.wait(
        c,
        f"location.search==='?enginetest={case}' && !!window.q && !!q('#save-providers')",
    )
    check(
        "能力轨准确加载",
        """field('image','provider')?.value==='mflux' && row('image')?.innerText.includes('生产可用') &&
        qa('.mc-slot-table :is(tr.slot,tr.mc-collapsed)').length===initialCount""".replace(
            "initialCount", str(len(initial))
        ),
    )

    def shots(name):
        if case != "ok" or not folder:
            return
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
            (844, 390, "night"),
        ]:
            lib.size(c, w, h, theme)
            js("q('#view-root').scrollTop=0;scrollTo(0,0)")
            if name == "路由" and w in (390, 820, 1280, 1440):
                print(
                    f"路由 {w} 像素 表体高度",
                    js(
                        "Math.round(q('.mc-slot-table tbody').getBoundingClientRect().height)"
                    ),
                )
            if not old:
                check(
                    f"{name} {w} 屏内",
                    """document.documentElement.scrollWidth<=innerWidth+1 && q('#view-root').scrollWidth<=q('#view-root').clientWidth+1 &&
                qa('[data-eng-panel]:not([hidden]) .table-wrap').every(e=>e.scrollWidth<=e.clientWidth+1)""",
                )
            bc.capture(c, folder, f"引擎-{'改前' if old else '改后'}-{name}-{w}", 120)
        lib.size(c, 1440, 900, "day")

    shots("路由")
    click("[data-eng-tab=instances]")
    check("实例装载", "qa('.engine-inst').length===3")
    shots("实例")
    click("[data-eng-tab=slots]")
    if old:
        js("fire(field('image','provider'),'draw_things','change')")
        print(
            "改前换引擎后仍显示生产可用",
            js("row('image').innerText.includes('生产可用')"),
        )
        js("row('image').querySelector('.mc-param-badge').click()")
        lib.wait(c, "!!q('tr.mc-detail')")
        print("改前展开详情后引擎", js("field('image','provider').value"))
        return
    if case == "ok":
        js("location.hash='#models/0'")
        check("回仓库", "q('#repo-rows')")
        js("location.hash='#models/1'")
        check(
            "返回后每条已配置轨可查证据",
            """qa('tr.slot').length===7 &&
            qa('tr.slot').every(tr=>tr.querySelector('[data-val-history]')&&tr.querySelector('[data-env-check]'))""",
        )
    js("import('/js/views/models/engines.js').then(E=>{window.eng=E})")
    check(
        "路由默认项与云视频禁用",
        "qa('[data-route-cap]').length===6 && !field('text','default').checked && field('video','default','cloud').disabled && typeof eng.locateEngine==='function' && !guarded()",
    )
    js("fire(field('image','provider'),'draw_things','change')")
    check(
        "切换后不显示旧生产验证",
        """row('image').innerText.includes('待保存') && !row('image').innerText.includes('生产可用') &&
          !row('image').querySelector('[data-env-check],[data-val-history]')""",
    )
    check("变更保护", "guarded()&&q('[data-route-cap=image]').dataset.phase==='dirty'")
    js(
        "import('/js/edit-session.js').then(E=>E.guardEdit({}).then(v=>window.allowed=v));void 0"
    )
    check("离开保护显示确认", "visible(q('[data-d-cancel]'))")
    click("[data-d-cancel]")
    check(
        "取消离开后保留编辑",
        "window.allowed===false&&!visible(q('[data-d-cancel]'))&&field('image','provider').value==='draw_things'",
    )
    click("[data-route-cap=image]")
    js("row('image').querySelector('.mc-param-badge').click()")
    check(
        "展开详情不丢选型",
        """field('image','provider').value==='draw_things' &&
         visible(detail('image')) && qa('.mc-slot-table tr.slot:not([hidden])').length===2""",
    )
    js("fire(detail('image').querySelector('[data-n=notes]'),'保留我呀')")
    click("#slots-expand")
    click("#slots-expand")
    check(
        "折叠与批量展开不丢备注",
        """detail('image').querySelector('[data-n=notes]').value==='保留我呀'""",
    )
    js("fire(field('image','provider'),'mflux','change')")
    check(
        "参数明细直接可读",
        """detail('image').querySelector('.er-specs')?.innerText.includes('默认 1024') &&
        !!row('image').querySelector('[data-val-history]')""",
    )
    if case == "ok" and folder:
        js("row('image').scrollIntoView({block:'center'})")
        bc.capture(c, folder, "引擎-改后-参数-1440")
        lib.size(c, 390, 844, "night")
        js("detail('image').scrollIntoView({block:'center'})")
        check(
            "手机参数明细不溢出",
            """q('.mc-slot-table').parentElement.scrollWidth<=q('.mc-slot-table').parentElement.clientWidth+1 &&
            qa('.er-specs').every(el=>el.scrollWidth<=el.clientWidth+1)""",
        )
        bc.capture(c, folder, "引擎-改后-参数-390")
        lib.size(c, 1440, 900)
    js("fire(detail('image','cloud').querySelector('[data-f=key_env]'),'99 invalid')")
    click("[data-route-cap=text]")
    click("#save-providers")
    check(
        "无效配置回到隐藏字段且不发请求",
        """document.activeElement.dataset.f==='key_env' && !writes.length && visible(q('.er-notice'))""",
    )
    js("fire(detail('image','cloud').querySelector('[data-f=key_env]'),'')")
    click("[data-route-cap=text]")
    js("field('text','default').click()")
    js(
        "window.fakeCheck=true;window.other=true;row('image').querySelector('[data-env-check]').click()"
    )
    check(
        "检查锁定型号并拒绝采纳其他人的新版本",
        """modelBody?.match_target && modelBody.model==='flux1-schnell' &&
        q('.er-notice').innerText.includes('其他地方修改')""",
    )
    js("window.other=false;window.rejectSave=true")
    click("#save-providers")
    check(
        "切换折叠默认轨仍完整提交",
        """writes[0]?.length===10 && writes[0][0].is_default && !writes[0][1].is_default &&
        writes[0][2].notes==='保留我呀' && writes[0][2].seen_version!=='external'""",
    )
    check("冲突明确提示", "visible(q('[data-d-cancel]'))")
    click("[data-d-cancel]")
    check(
        "取消冲突保留输入",
        """!q('#save-providers').disabled && guarded() &&
          detail('image').querySelector('[data-n=notes]').value==='保留我呀'""",
    )
    js("window.rejectSave=false;window.mismatch=true")
    click("#save-providers")
    check(
        "未核对回执不能报已保存",
        """!q('#save-providers').disabled && guarded() && q('.er-notice').innerText.includes('回执') &&
          q('#save-state').innerText!=='已保存'""",
    )
    js("window.mismatch=false;window.holdSave=true")
    click("#save-providers")
    check("提交锁", "q('#save-providers').disabled && window.releaseSave")
    click("#save-providers")
    js(
        "fire(detail('image').querySelector('[data-n=notes]'),'  请求中的下一次编辑  ');window.holdSave=false;releaseSave()"
    )
    check(
        "保存途中新增的编辑独立保留",
        """writes.length===3 && guarded() && !q('#save-providers').disabled &&
        q('#save-state').innerText.includes('待存') && detail('image').querySelector('[data-n=notes]').value==='  请求中的下一次编辑  '""",
    )
    click("#save-providers")
    check(
        "第二次保存采用新版本",
        """writes.length===4 && writes[3][2].seen_version!==writes[2][2].seen_version &&
        q('#save-state').innerText==='已保存' && !guarded()""",
    )
    actual = bc.api("/api/providers", token)
    assert (
        actual[0]["is_default"]
        and not actual[1]["is_default"]
        and actual[2]["notes"] == "请求中的下一次编辑"
    )
    js("eng.locateEngine(q('#view-root'),{capability:'text',backend:'cloud'})")
    check(
        "空路由定位只读无副作用",
        """row('text','cloud').hasAttribute('data-engine-located') &&
          row('text','cloud').querySelector('[data-env-check]').disabled && !field('text','default','cloud').checked && !guarded()""",
    )
    js("row('text','cloud').querySelector('[data-val-history]').click()")
    check(
        "未配置轨仅可查阅历史",
        "visible(q('#val-modal')) && q('#val-submit').disabled && q('#val-error').innerText.includes('未配置')",
    )
    click("#val-close")
    check("关闭只读弹窗", "!visible(q('#val-modal'))")
    click("[data-eng-tab=instances]")
    click("[data-host=error]")
    check(
        "仅异常实例",
        """qa('tr.engine-inst:not([hidden])').length===1 && visible(q('[data-inst="12"]'))""",
    )
    js("fire(q('[data-find-node]'),'node-11')")
    check(
        "无匹配可清除",
        """visible(q('[data-reset-nodes]')) && !qa('tr.engine-inst:not([hidden])').length""",
    )
    click("[data-reset-nodes]")
    js("fire(q('[data-find-node]'),'#11')")
    check(
        "精确编号",
        """qa('tr.engine-inst:not([hidden])').length===1 && visible(q('[data-inst="11"]'))""",
    )
    js("window.located=eng.locateEngine(q('#view-root'),{instance_id:12})")
    check(
        "定位实例清空筛选不误选",
        """located && q('[data-inst="12"]').hasAttribute('data-engine-located') &&
        visible(q('[data-inst="12"]')) && !eng.locateEngine(q('#view-root'),{instance_id:'12.4'}) && !ops.length""",
    )
    lib.size(c, 320, 568, "night")
    click('[data-act-edit-gpu="12"]')
    check(
        "规格弹窗无横滚",
        """q('dialog.er-gpu').scrollWidth<=q('dialog.er-gpu').clientWidth+1 && q('dialog.er-gpu').getBoundingClientRect().right<=innerWidth &&
        q('dialog.er-gpu').getBoundingClientRect().left>=10 && q('[data-gpu-save]').getBoundingClientRect().bottom<=innerHeight""",
    )
    if case == "ok" and folder:
        bc.capture(c, folder, "引擎-改后-规格-320")
    js("fire(q('[data-gpu-price]'),'1.0000001')")
    click("[data-gpu-save]")
    check(
        "拒绝舍入微额费用",
        """q('[data-gpu-price]')?.validity.customError && !ops.length""",
    )
    js(
        "fire(q('[data-gpu-price]'),'0.000007');window.oldButton=q('[data-act-edit-gpu]')"
    )
    click("[data-gpu-save]")
    check(
        "按微单位原样保存",
        """ops[0]?.[2].hourly_price_micros===7 && !oldButton.isConnected && !!q('[data-act-edit-gpu]')""",
    )
    lib.size(c, 1280, 800)
    lib.size(c, 320, 568)
    click("#btn-toggle-add-inst")
    check(
        "窄屏登记面板显示且聚焦端点",
        "visible(q('#panel-add-inst')) && q('#panel-add-inst').scrollWidth<=q('#panel-add-inst').clientWidth+1 && document.activeElement===q('#eng-endpoint')",
    )
    if case == "ok" and folder:
        bc.capture(c, folder, "引擎-改后-登记-320")
    lib.size(c, 1280, 800)
    js("fire(q('#eng-endpoint'),'https://bad.example.invalid/?bad=1')")
    click("#eng-add")
    check(
        "非法端点无提交且保护登记输入",
        """q('#eng-endpoint').validity.customError && ops.length===1 && guarded()""",
    )
    js("fire(q('#eng-endpoint'),'')")
    click("#btn-close-add-inst")
    check("还原登记输入解除保护", "!guarded()")
    js("window.ops=[];eng.probeAllConnections().then(v=>window.probeData=v)")
    check(
        "探测失败不沿用快照",
        """window.probeData?.engineList.items.find(x=>x.id===11).health_state==='unknown' &&
         probeData.engineList.items.find(x=>x.id===12).health_state==='ok' && probeData.cloudRows===undefined""",
    )
    js("eng.openProbeResults({items:[]},[])")
    check(
        "零检查不能全部就绪",
        """q('.probe-results').innerText.includes('本轮未检查') && !q('.probe-results').innerText.includes('全部就绪')""",
    )
    click("[data-close-probe-res]")
    check("关闭探测窗", "!q('.probe-results')")
    js("eng.openProbeResults({items:[],failed:true},null)")
    check(
        "失败回执不能冒充未登记",
        """q('.probe-results').innerText.includes('本次检查失败') && !q('.probe-results').innerText.includes('尚未登记')""",
    )
    click("[data-close-probe-res]")
    for error in ["newMissing", "newWarning", "newOffline", None]:
        js(
            f"window.ops=[];window.newMissing=false;window.newOffline=false;window.newWarning=false;window.{error or 'ok'}=true;window.oldButton=q('[data-act-replace-url]')"
        )
        click('[data-act-replace-url="11"]')
        js("fire(q('[data-node-url]'),'https://next.example.invalid')")
        click("[data-node-confirm]")
        if error:
            check(
                "新登记异常不撤旧实例 " + error,
                """q('[data-node-confirm]')?.disabled && !ops.some(r=>r[0]==='DELETE'||r[0]==='PATCH') &&
                  nodes.some(r=>r.id===11) && ops[0][2].enabled===false""",
            )
            click("[data-node-cancel]")
            js("if(nodes.at(-1)?.id===20)nodes.pop()")
        else:
            check(
                "先核对再启用再撤旧",
                """ops.map(a=>a[0]).join(',')==='POST,POST,PATCH,DELETE' && ops[1][1].endsWith('20/probe') &&
                 ops[2][2].enabled===true && ops[3][1].endsWith('/11') && !nodes.some(r=>r.id===11)""",
            )
        check(
            "实例列表回读 " + str(error),
            """!oldButton.isConnected && !!q('[data-act-replace-url]')""",
        )
    check("无未知写请求及页面异常", "!unknownWrites.length && !__errs.length")


MUTATIONS = [
    (
        "engines.js",
        "const stale = routeChanged(r,value);",
        "const stale = false;",
        "切换后不显示旧生产验证",
    ),
    (
        "engines.js",
        "v.version!==before[i].version",
        "false",
        "检查锁定型号并拒绝采纳其他人的新版本",
    ),
    (
        "engine-routes.js",
        "!selected.has(r.capability)",
        "true",
        "切换折叠默认轨仍完整提交",
    ),
    (
        "engines.js",
        "edited(v,rows[i])",
        "false",
        "未核对回执不能报已保存",
    ),
    (
        "engines.js",
        "valid ? receipt.state : 'unknown'",
        "valid ? receipt.state : r.health_state",
        "探测失败不沿用快照",
    ),
    ("engines.js", "!queried.length ?", "false ?", "零检查不能全部就绪"),
    ("instances.js", "probe.state!=='ok'", "false", "新登记异常不撤旧实例 newOffline"),
]


def main():
    if not __debug__:
        raise SystemExit("回归校验不可关闭断言")
    p = argparse.ArgumentParser()
    group = p.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    p.add_argument("--screenshots", type=Path)
    a = p.parse_args()
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_PILOT_DESKTOP_PREPARATION="1"
    )
    with tempfile.TemporaryDirectory() as tmp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "web")
            if a.mutations
            else a.before
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            if a.mutations:
                for n, (file, source, wrong, title) in enumerate(MUTATIONS):
                    path = front / "js/views/models" / file
                    old = path.read_text()
                    assert old.count(source) == 1, source
                    try:
                        path.write_text(old.replace(source, wrong))
                        exercise(c, token, None, False, n)
                    except AssertionError as err:
                        if err.args[0][0] != title:
                            raise
                        print("精确拦截", title, flush=True)
                    else:
                        raise AssertionError("未检出 " + title)
                    finally:
                        c.eval(
                            "import('/js/edit-session.js').then(E=>E.setEditSession(null))"
                        )
                        path.write_text(old)
            exercise(c, token, a.screenshots, bool(a.before), "ok")


if __name__ == "__main__":
    main()
