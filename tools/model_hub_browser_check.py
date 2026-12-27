"""模型中心往返、交叉验证、并发与故障定位。只写临时库，不启用执行器。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import pipeline_links_browser_check as links
import production_browser_check as bc


RECORD = (
    links.RECORD
    + r"""
window.checks=[];window.historyRequests=[];window.denied=[];
const startFetch=window.fetch;
const sample={label:'舟行',model_code:'same',provider:'bridge',status:'available',status_label:'就绪',
  role:'primary',backend:'local'};
window.fetch=async(input,opts={})=>{
  const u=new URL(input.url||input,location.href);
  const path=u.pathname;
  if (window.checkValidation && path.startsWith('/api/providers/validate-job/') && opts.method==='POST'){
    checks.push(JSON.parse(opts.body));
    if(window.delayValidation) await new Promise(resolve=>window.finishValidation=resolve);
    return Response.json({id:19});
  }
  if (window.delayHistory && path==='/api/providers/validations' && u.searchParams.get('limit')==='100'){
    window.delayHistory=false;
    await new Promise(resolve=>window.finishHistory=resolve);
    return Response.json({detail:'过期历史'}, {status:503});
  }
  if ((opts.method||'GET')!=='GET' && /^\/api\/(models|engines|providers|jobs|pipeline|model-policies)/.test(path)){
    denied.push(path);
    return Response.json({detail:'禁止提交、同步或探测'},{status:403});
  }
  if (path==='/api/engines') return Response.json({service_engines:['comfyui'],items:
    [16,23].map(id=>({id,display_name:'绘景 '+id,engine_code:'comfyui',connection_type:'local_http',
      endpoint:'https://test.invalid',enabled:true,cloud_provider:'colab',gpu_name:'L4',vram_gb:24,
      health_state:id===16?'ok':'missing',health_detail:'隔离测试',currency:'CNY'}))});
  if (path===window.failAt) return Response.json({detail:'测试读取失败'},{status:503});
  if (path==='/api/providers/validations') historyRequests.push(Object.fromEntries(u.searchParams));
  if (path==='/api/model-policies/resolve/bridge') {
    const local=sample,cloud={...local,backend:'cloud',needs_cloud_confirm:true};
    const data={slot_model:'same',slot_provider:'bridge',suggested_mode:'cloud',enabled:true,
      required:[],blockers:[],candidates:[local,cloud]};
    if (sceneTest==='fallback') Object.assign(data,{suggested_mode:'local',candidates:[{...local,role:'fallback'}]});
    if (sceneTest==='missing') Object.assign(data,{candidates:[local]});
    if (sceneTest==='clear') Object.assign(data,{slot_model:'',slot_provider:''});
    if (sceneTest==='remote') Object.assign(data,{suggested_mode:'',candidates:[{...local,backend:'remote'}]});
    if (sceneTest==='ambiguous') Object.assign(data,{suggested_mode:''});
    if (sceneTest==='slow') await new Promise(r=>window.resumeScene=r);
    if (sceneTest==='off') Object.assign(data,{candidates:[local,{...cloud,provider:'off'}]});
    return Response.json(data);
  }
  return startFetch(input,opts);
};
"""
)

SCENES = r"""(async()=>{
 const {bindJobScenes}=await import('/js/views/generate-scenes.js');
 const root=document.createElement('div');root.hidden=true;document.body.append(root);
 root.innerHTML=`<select id="jm-capability"><option>image</option></select><select id="jm-scene"></select>
  <select id="jm-mode"><option>local</option><option>cloud</option></select>
  <input id="jm-template"><input id="jm-project"><div id="jm-params"><input></div><input id="jm-engine"><select id="jm-route"></select><p id="jm-hint"></p>
  <div id="jm-scene-panel"></div><div id="jm-scene-prefill"></div>`;
 const $=id=>root.querySelector('#jm-'+id);
 const scene={scene_key:'bridge',scene_label:'舟行',capability:'image',enabled:true,
   slot_provider:'bridge',slot_model:'same',suggested_mode:'cloud'};
 const optionsFor=()=>[{provider:'bridge',model:'same'},{provider:'other',model:'x'},{provider:'other',model:'y'}];
 const refreshRouteSelect=(provider=$('engine').value)=>{
    $('engine').value=provider;
    $('route').innerHTML=optionsFor().map((v,i)=>provider===v.provider?`<option value="${i}">${v.model}</option>`:'').join('');
 };
 refreshRouteSelect('other'); $('route').value='2';
 const app=bindJobScenes({root,state:{scenes:[scene]},modeChoices:()=>[{value:'local'},{value:'cloud'}],
   refreshRouteSelect,optionsFor,renderParams(){},renderCostSection(){}});
 window.scene=t=>{window.sceneTest=t; app.refreshSceneSelect('bridge')};
 window.same=()=>$('mode').value==='local' && $('engine').value==='other' && $('route').value==='2';
 window.loaded=()=>!!$('scene-panel').querySelector('tbody');
 window.takeover=()=>app.clearScenePrefillTrace();
})()"""


def seed(token):
    from db import get_conn
    from repositories.model_center import model_center
    from repositories.validation import validations

    data = links.seed(token)
    for location in ("remote", "local"):
        model_center.create(
            dict(
                capability="image",
                backend=location,
                provider="mflux",
                source=location,
                model_code="flux1-schnell",
                engine_code="mflux",
                display_name="港湾速写",
                enabled=True,
                version="v1.6",
                created_by=bc.mc._admin_id(),
            )
        )
        validations.record(
            dict(
                capability="image",
                backend=location,
                provider="mflux",
                model="flux1-schnell",
                kind="env_check",
                state="missing",
                detail="隔离检查 · " + location,
            )
        )
    with get_conn() as conn:
        conn.execute(
            "UPDATE job SET provider_code='mflux',model_code='flux1-schnell',engine_instance_id=23 WHERE id=?",
            (data["job"],),
        )
    rows = bc.api("/api/providers", token)
    for row in rows:
        if row["capability"] == "image" and row["backend"] == "local":
            row.update(provider="mflux", model="flux1-schnell", enabled=True)
    bc.api(
        "/api/providers",
        token,
        "PUT",
        [
            dict(
                id=r["id"],
                provider=r["provider"],
                model=r["model"],
                enabled=r["enabled"],
                is_default=r["is_default"],
                seen_version=r["version"],
            )
            for r in rows
        ],
    )
    bc.api(
        "/api/context",
        token,
        "PUT",
        dict(project_id=data["pid"], episode_id=data["eids"][0]),
    )
    return data


def verify(c, d, folder, case):
    js = c.eval
    job, key, rid = d["job"], d["key"], d["main"]

    def test(label, expr):
        if (
            bc.wait_for(c, "Boolean(" + expr + ")", timeout=7 if case == "ok" else 3)
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js("""[location.hash,window.__errs,notices,denied,
             historyRequests.slice(-2),document.activeElement?.outerHTML.slice(0,90),
             q('#view-root')?.innerText.slice(0,320)]"""),
                )
            )
        print("通过", label, flush=True)

    def click(css):
        res = c.cmd(
            "Runtime.evaluate",
            expression=f"q({json.dumps(css)}).click()",
            userGesture=True,
        )
        assert "exceptionDetails" not in res, (css, res)

    def go(view, **kw):
        js(f"{lib.NAVIGATE}({json.dumps(view)},{json.dumps(kw)})")

    def shot(name):
        bc.capture(c, folder, name)

    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?mh={case}#models/0")
    if not bc.wait_for(
        c, f"location.search==='?mh={case}' && window.q && !!q('#mc-add')", 8
    ):
        raise AssertionError(
            js(
                "[location.href,window.__errs,typeof window.q,document.body.innerText.slice(0,420),window.denied,performance.getEntriesByType('resource').slice(-7).map(r=>r.name)]"
            )
        )
    click("#mc-sync-cloud")
    test(
        "同步前说明退役清理且尚未写入",
        "q('.ui-confirm:not([hidden])')?.innerText.includes('退役') && !denied.length",
    )
    click("[data-d-cancel]")
    test("取消同步不写入", "!denied.length && visible(q('#mc-sync-cloud'))")
    js(SCENES)
    for mode, label in [
        ("fallback", "唯一备用轨不自动接管"),
        ("missing", "跨位置同名不误选"),
        ("clear", "清空建议后不采用旧值"),
        ("ambiguous", "旧建议跨位置重名要求手选"),
    ]:
        js(f"scene('{mode}')")
        test(label, "loaded() && same() && !q('#jm-scene-undo')")
    js("scene('remote')")
    test(
        "旧建议不得自动匹配远程自建",
        "loaded() && same() && !q('#jm-scene-panel tbody').innerText.includes('建议轨') && !q('[data-scene-use]')",
    )
    js("scene('slow')")
    lib.wait(c, "!!window.resumeScene")
    js("takeover();resumeScene()")
    test("迟到的建议不覆盖手动接管", "loaded() && same()")
    for field, event in [
        ("#jm-template", "change"),
        ("#jm-params input", "input"),
        ("#jm-project", "change"),
    ]:
        js("window.resumeScene=null;scene('slow')")
        lib.wait(c, "!!window.resumeScene")
        js(
            f"q('{field}').dispatchEvent(new Event('{event}',{{bubbles:true}}));resumeScene()"
        )
        test("迟到建议尊重手动修改 " + field, "loaded() && same()")
    js("scene('ok')")
    test(
        "同名时按建议位置选择",
        "loaded() && q('#jm-mode').value==='cloud' && !!q('#jm-scene-undo')",
    )
    click("#jm-scene-undo")
    test("撤销恢复原引擎和具体档位", "same()")
    js("scene('ok')")
    lib.wait(c, "!!q('#jm-scene-undo')")
    js("scene('fallback')")
    test("换场景不沿用原自动预填", 'loaded() && same() && !q("#jm-scene-undo")')
    js("scene('off')")
    lib.wait(c, "loaded()")
    click('[data-scene-use="1"]')
    test("不可提交候选不重置已选档位", "same() && !!q('#jm-hint').innerText")
    js("window.failAt='/api/model-policies'")
    go("models", sub=2)
    test(
        "策略失败保留真实目录且不允许空表覆盖",
        """q('[data-mh-retry]') && q('.mc-strip b').textContent!=='0' && !q('#save-policies')""",
    )
    js("window.failAt=null")
    click("[data-mh-retry]")
    test("重读恢复策略", "!!q('#save-policies')")
    js("window.failAt='/api/models'")
    go("models", sub=0)
    test(
        "目录失败不显示伪零",
        "q('[data-mh-retry]') && q('#mc-add').disabled && !q('.mc-strip') && !q('.ml-library')",
    )
    js("window.failAt=null")
    go("generate", sub=0, param=job)

    def drawer():
        test(
            "作业抽屉显示本次模型、验证与实例入口",
            f"""qa('[data-mh-job="{job}"]').filter(visible).length===3""",
        )

    drawer()
    shot("作业-模型入口")
    if case == "ok":
        js("window.pauseAt='/api/models';window.releaseLink=null")
        click('[data-mh-job][data-subpage="0"]')
        lib.wait(c, "!!window.releaseLink")
        js("window.pauseAt=null")
        go("models", sub=0)
        js("releaseLink();new Promise(r=>setTimeout(r,150))")
        test(
            "中断跳转不污染下一次普通访问",
            "visible(q('#repo-search')) && !q('[data-mh-back]')",
        )
        go("generate", sub=0, param=job)
        drawer()
    click('[data-mh-job][data-subpage="0"]')
    test(
        "作业定位同名本地登记",
        """q('[data-mh-back]') && qa('#repo-rows tr').some(r=>
      r.dataset.modelKey===JSON.stringify(['image','local','mflux','flux1-schnell'])
      && r.querySelector('[aria-pressed=true][data-select]'))""",
    )
    shot("作业-对应登记")
    click("[data-mh-back]")
    drawer()
    js("historyRequests.length=0;window.failAt='/api/providers/validations'")
    click('[data-mh-job][data-subpage="3"]')
    test(
        "验证失败保留来源并提供重试",
        "visible(q('[data-mh-back]')) && visible(q('[data-mh-retry]'))",
    )
    js("window.failAt=null")
    click("[data-mh-retry]")
    test(
        "失败重试保留四维和返回来源",
        """visible(q('[data-mh-back]')) && historyRequests.length===1 &&
      historyRequests[0].model==='flux1-schnell' && historyRequests[0].provider==='mflux' &&
      historyRequests[0].capability==='image' && historyRequests[0].backend==='local' &&
      q('#mc-val-rows').innerText.includes('local') && !q('#mc-val-rows').innerText.includes('remote')""",
    )
    click("[data-mh-back]")
    drawer()
    js("historyRequests.length=0")
    click('[data-mh-job][data-subpage="3"]')
    test(
        "首次请求四维过滤且不重复加载",
        """visible(q('#mc-val-rows')) && historyRequests.length===1 &&
      historyRequests[0].model==='flux1-schnell' && historyRequests[0].provider==='mflux' &&
      historyRequests[0].capability==='image' && historyRequests[0].backend==='local'
      && q('#mc-val-rows').innerText.includes('local') && !q('#mc-val-rows').innerText.includes('remote')""",
    )
    shot("作业-核对凭据")
    click("[data-mh-back]")
    drawer()
    click('[data-mh-job][data-subpage="1"]')
    test("作业精确定位实例", "visible(q('[data-engine-located][data-inst=\"23\"]'))")
    click("[data-mh-go=monitor]")
    test(
        "监控只读展示两台云端实例",
        "qa('[data-mh-instance]').filter(visible).length===2",
    )
    click('[data-mh-instance="16"]')
    test(
        "监控进入指定实例",
        "visible(q('[data-engine-located][data-inst=\"16\"]')) && q('[data-mh-back]').textContent.includes('#16')",
    )
    shot("监控-定位实例")
    click("[data-mh-back]")
    test("返回原监控行", "document.activeElement?.dataset.mhInstance==='16'")
    go("pipeline", sub=0)
    test("产线列表加载", f"""visible(q('[data-open-run="{rid}"]'))""")
    click(f'[data-open-run="{rid}"]')
    test(
        "载入目标运行",
        f"""q('#pl-detail h2')?.innerText.includes('#{rid}') && (q('[data-graph-key="{key}"]') || q('[data-pl-key="{key}"]'))""",
    )
    if js("!!q('[data-current-node]')"):
        click(f'[data-graph-key="{key}"]')
    node = f'[data-pl-key="{key}"] [data-pl-model]'
    test("产线第二个镜头的本地能力入口", f"visible(q({json.dumps(node)}))")
    shot("产线-节点入口")
    click(node)
    test(
        "产线直达本地图像轨",
        """visible(q('[data-engine-located][data-cap=image][data-backend=local]'))""",
    )
    shot("产线-能力轨")
    click("[data-mh-back]")
    test(
        "返回原产线与镜头",
        f"""q('#pl-detail h2')?.innerText.includes('#{rid}') && document.activeElement?.dataset.plKey==='{key}'""",
    )
    go("models", sub=1)
    row = "tr.slot[data-cap=image][data-backend=local]"
    click(row + " [data-val-history]")
    test(
        "从目标轨读对应历史",
        """visible(q('#val-job')) && q('#val-list').innerText.includes('local') && !q('#val-list').innerText.includes('remote')""",
    )
    js(
        """q('#val-kind').value='artifact_review'; q('#val-kind').dispatchEvent(new Event('change')); q('#val-job').value=7"""
    )
    click("#val-submit")
    test(
        "产物验收必须明确选择",
        "!denied.length && !q('#val-passed').value && q('#val-error').innerText.includes('结论')",
    )
    js(
        """q('#val-passed').value='pass';q('#val-job').value=9;q('#val-job').dispatchEvent(new Event('input'))"""
    )
    test("换作业不沿用上次结论", "!q('#val-passed').value")
    test("真实模型不接受模拟凭据", "q('#val-kind option[value=mock]').disabled")
    shot("验证-主动选择")
    click("#val-close")
    lib.wait(c, "q('#val-modal').hidden")
    if case == "ok":
        js("window.checkValidation=true;window.delayValidation=true")
        for attempt in range(2):
            click(row + " [data-val-history]")
            lib.wait(c, "visible(q('#val-job'))")
            js("q('#val-job').value=9")
            click("#val-submit")
            if attempt == 0:
                lib.wait(c, "!!window.finishValidation")
                click("#val-close")
                lib.wait(c, "q('#val-modal').hidden")
            else:
                test(
                    "关闭重开仍阻止重复登记",
                    "checks.length===1 && checks[0].match_target && checks[0].job_id===9 && q('#val-error').innerText.includes('等待回执')",
                )
        js("window.delayValidation=false; finishValidation()")
        click("#val-close")
        lib.wait(c, "q('#val-modal').hidden")
        js("window.delayHistory=true")
        click(row + " [data-val-history]")
        lib.wait(c, "!!window.finishHistory")
        js("q('#val-job').value=10")
        click("#val-submit")
        test(
            "新凭据已刷新",
            "checks.length===2 && q('#val-list').innerText.includes('local') && visible(q('#val-submit'))",
        )
        js("finishHistory();new Promise(r=>setTimeout(r,180))")
        test(
            "旧历史失败不覆盖新摘要",
            "q('#val-list').innerText.includes('local') && !q('#val-list').innerText.includes('过期历史')",
        )
        click("#val-close")
        lib.wait(c, "q('#val-modal').hidden")
    for w, h, theme in [
        (320, 568, "day"),
        (390, 844, "night"),
        (820, 1180, "day"),
        (1280, 800, "night"),
        (2560, 1440, "day"),
    ]:
        lib.size(c, w, h, theme)
        test(
            f"概览与联动导航无横溢 {w}",
            """qa('[data-mh-go]').length===4 && qa('[data-mh-go]').every(b=>
           visible(b) && b.getBoundingClientRect().left>=0 && b.getBoundingClientRect().right<=innerWidth+1)
           && document.documentElement.scrollWidth<=innerWidth+1""",
        )
        if w <= 820:
            click(".mh-disclose")
            test(f"展开概览 {w}", "visible(q('.mc-strip'))")
            click(".mh-disclose")
    go("models", sub=0)
    js("qa('.toast-x').forEach(b=>b.click())")
    lib.wait(c,"!qa('.toast-x').some(visible)")
    for w, h in [(320, 568), (844, 390), (390, 844)]:
        lib.size(c, w, h, "day" if w == 320 else "night")
        js("q('#view-root').scrollTop=0;scrollTo(0,0)")
        test(
            f"短屏直达入口 {w}",
            "visible(q('.mh-jump')) && q('.mh-jump').getBoundingClientRect().bottom<=innerHeight",
        )
        click(".mh-jump")
        test(
            f"聚焦可见的第一档 {w}",
            """(()=>{const el=document.activeElement;
           const r=el.getBoundingClientRect();return el.matches('[data-select]') && r.top>=48 && r.bottom<=innerHeight
           && el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))})()""",
        )
        shot("短屏直达-" + str(w))
    test(
        "无生成、外联探测和写配置请求，无未捕获异常",
        "!denied.length && !window.__errs?.length",
    )


MUTATIONS = [
    (
        "views/models.js",
        "if (target) return openModelTarget(target);",
        "",
        "失败重试保留四维和返回来源",
    ),
    (
        "views/generate-scenes.js",
        "if (event.target.closest('#jm-params, #jm-template, #jm-project'))",
        "if (false)",
        "迟到建议尊重手动修改 #jm-template",
    ),
    (
        "views/generate-scenes.js",
        "matches[0].role!=='fallback'",
        "true",
        "唯一备用轨不自动接管",
    ),
    (
        "views/generate-scenes.js",
        "revision===manualRevision",
        "true",
        "迟到的建议不覆盖手动接管",
    ),
    ("views/models/shared.js", "passed.value=''; };", "};", "换作业不沿用上次结论"),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--screenshots", type=Path)
    args = p.parse_args()
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1")
    with tempfile.TemporaryDirectory() as tmp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "front")
            if args.mutations
            else None
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            d = seed(token)
            if args.mutations:
                for i, (path, before, after, label) in enumerate(MUTATIONS):
                    file = front / "js" / path
                    clean = file.read_text()
                    assert clean.count(before) == 1, before
                    file.write_text(clean.replace(before, after))
                    try:
                        verify(c, d, None, f"bad{i}")
                    except AssertionError as e:
                        if e.args[0][0] != label:
                            raise
                        print("精确拦截", label, flush=True)
                    else:
                        raise AssertionError("漏拦 " + label)
                    finally:
                        file.write_text(clean)
                        c.eval("sessionStorage.clear()")
                print("恢复正向检查", flush=True)
            verify(c, d, args.screenshots, "ok")


if __name__ == "__main__":
    main()
