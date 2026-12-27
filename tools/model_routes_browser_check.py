"""模型中心调用策略与验证记录。隔离 Chromium、临时库，无 Worker 或外部推理。"""

import argparse
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + """
const prior=window.fetch;
window.saves=[];
window.reads=[];
window.fetch=async(input,init={})=>{
 const url=new URL(input.url||input,location.href);
 const path=url.pathname;
 if(url.origin!==location.origin) throw Error("拒绝访问外部 "+url.origin);
 if(path==='/api/model-policies' && init.method==='PUT'){
    saves.push(JSON.parse(init.body));
    if(window.holdSave) await new Promise(r=>{window.resumeSave=r});
    if(window.failSave) throw Error("模拟保存中断");
 }
 const history=path==='/api/providers/validations';
 if(history){
    reads.push(Object.fromEntries(url.searchParams));
    if(window.failHistory) throw Error('模拟验证记录中断');
    if(window.pauseHistory) {
      window.pauseHistory=false;
      await new Promise(r=>{window.resumeHistory=r});
    }
 }
 const response=await prior(input,init);
 if(history && window.mismatch){
   const items=await response.json();
   return Response.json(items.map(item=>({...item,backend:'alien'})),{headers:{'x-total-count':String(items.length)}});
 }
 // 除健康状态依赖主机的候选外，策略保存、完整路由、验证记录都走隔离后端。
 if(path.endsWith('/resolve/scene_prompt')) {
   const body=await response.json();
   const candidates=[
     ['local','ollama','qwen3:8b','Qwen 3 · 8B','primary'],
     ['local','ollama','qwen3-vl:4b','Qwen 3 VL · 4B','primary'],
     ['cloud','deepseek','deepseek-flash','DeepSeek Flash','fallback'],
     ['remote','ollama','qwen3:8b','自建文本服务','primary']
   ].map(([backend,provider,model_code,label,role])=>({backend,provider,model_code,label,role,
        status:'unverified',status_label:'待验证',needs_cloud_confirm:backend==='cloud'}));
   return Response.json({...body,candidates,blockers:['其他文本档缺少结构化输出']});
 }
 return response;
};
window.pick=(selector,value)=>{const sel=q(selector);sel.value=value;sel.dispatchEvent(new Event('change',{bubbles:true}))};
window.onstage=sel=>qa(sel).filter(visible).every(el=>{
 const box=el.getBoundingClientRect();return box.left>=-1 && box.right<=innerWidth+1;
});
window.pRow=key=>q('tr.policy[data-key='+key+']');
window.slot=key=>pRow(key)?.querySelector('[data-f=slot]');
window.fire=sel=>q(sel).click();
"""
)

SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def seed():
    from db import get_conn
    from repositories.model_center import model_center
    from repositories.validation import validations

    with get_conn() as conn:
        conn.execute("""UPDATE provider_config SET provider='ollama', model='qwen3:8b', enabled=1
                        WHERE capability='text' AND backend='local'""")
        conn.execute("""UPDATE provider_config SET provider='deepseek', model='deepseek-flash', enabled=1
                        WHERE capability='text' AND backend='cloud'""")
        conn.execute("""UPDATE model_policy SET suggested_mode='local', slot_provider='ollama',
                        slot_model='qwen3:8b',enabled=1,fallback_mode='cloud',
                        fallback_provider='deepseek',fallback_model='deepseek-flash'
                        WHERE scene_key='scene_prompt'""")
        conn.execute("""UPDATE model_policy SET suggested_mode='', slot_provider='ollama',
                        slot_model='qwen3:8b', enabled=0 WHERE scene_key='character_bio'""")
        conn.execute("""UPDATE model_policy SET suggested_mode='cloud', slot_provider='old',
                        slot_model='retired', enabled=0 WHERE scene_key='text_extraction'""")
        conn.execute("""UPDATE model_policy SET required_json='["局部重绘","参考图","图生图"]'
                        WHERE scene_key='character_variant'""")
    for backend, provider, model in [
        ("local", "ollama", "qwen3:8b"),
        ("local", "ollama", "qwen3-vl:4b"),
        ("cloud", "deepseek", "deepseek-flash"),
        ("remote", "ollama", "qwen3:8b"),
    ]:
        if not model_center.find_registration("text", backend, provider, model):
            model_center.create(
                dict(
                    capability="text",
                    backend=backend,
                    provider=provider,
                    model_code=model,
                    source=backend,
                    engine_code=provider,
                    capabilities=[],
                )
            )

    def add(kind, status, detail, **fields):
        record = dict(
            capability="text",
            backend="local",
            provider="ollama",
            model="qwen3:8b",
            kind=kind,
            state=status,
            detail=detail,
        )
        validations.record({**record, **fields})

    for i in range(50):
        add("env_check", "ok", f"本地引擎环境检查 · 第 {i + 1} 次")
    add("mock", "ok", "模拟适配器通过")
    add("real_call", "ok", "文本调用完成")
    add(
        "artifact_review",
        "failed",
        "结构化输出缺少场景名称。" + "请复核返回字段。" * 15 + "结束 <img>",
    )
    add("target_machine", "ok", "本机基准通过")
    add("artifact_review", "ok", "同名云端记录", backend="cloud")
    add("artifact_review", "ok", "其他能力记录", capability="image")
    add("artifact_review", "ok", "已更换档位记录", model="qwen3-vl:4b")
    for kind in ["env_check", "real_call", "artifact_review"]:
        add(
            kind,
            "ok",
            "文本生产验证通过",
            backend="cloud",
            provider="deepseek",
            model="deepseek-flash",
        )


def exercise(c, case, folder, old):
    js = c.eval

    def check(label, expr):
        if (
            bc.wait_for(
                c,
                "Boolean(" + expr + ")",
                timeout=2 if case != "ok" and label == MUTATIONS[case][-1] else 12,
            )
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js(
                        "[location.hash,window.__errs,q('#view-root')?.innerText.slice(-980), window.reads?.at(-1),window.calls,window.saves?.length]"
                    ),
                )
            )
        print("通过", label, flush=True)

    def shot(title):
        if folder:
            bc.capture(c, folder, ("改前-" if old else "改后-") + title, 220)

    def views(selector, title, controls):
        for w, h, theme in SIZES:
            lib.size(c, w, h, theme)
            js(f"q('{selector}').scrollIntoView({{block:'start',behavior:'instant'}})")
            if not old:
                check(
                    f"{title} {w}",
                    f"document.documentElement.scrollWidth<=innerWidth+1 && onstage('{controls}') && !__errs.length",
                )
                if title == "验证记录" and w >= 820:
                    check(
                        f"验证状态同排对齐 {w}",
                        "new Set(qa('[data-evidence-kind] .chip').map(el=>Math.round(el.getBoundingClientRect().top))).size===1",
                    )
                if title == "调用策略":
                    check(
                        f"能力标签不越界 {w}",
                        "qa('.mc-req-pill').every(el=>el.getBoundingClientRect().right <= el.closest('td').getBoundingClientRect().right+1)",
                    )
                    if w <= 390:
                        check(
                            f"窄屏默认轨可收起 {w}",
                            "visible(q('[data-show-routes]')) && !visible(q('.mc-route'))",
                        )
                        lib.tap(c, "[data-show-routes]")
                        check(
                            f"窄屏默认轨可展开 {w}",
                            "visible(q('.mc-route')) && onstage('.mc-route')",
                        )
                        lib.tap(c, "[data-show-routes]")
            if folder and w in (1440, 820, 390):
                js(
                    f"document.activeElement.blur();q('{selector}').scrollIntoView({{block:'start',behavior:'instant'}})"
                )
                shot(f"{title}-{w}")
        lib.size(c, 1440, 900)

    lib.size(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?routes={case}#models/2")
    check(
        "策略真实加载",
        f"location.search==='?routes={case}' && window.qa && qa('tr.policy').length===9 && visible(q('#save-policies'))",
    )
    if case == "ok":
        views(
            ".card:has(.policy-table)" if old else "#mc-policies",
            "调用策略",
            ".mc-route, .policy-table select, .policy-table .fv-pick-btn, [data-resolve]",
        )
    if not old:
        check(
            "保留旧建议及撤销档",
            "slot('character_bio').value==='retained' && slot('text_extraction').selectedOptions[0].text.includes('retired')",
        )
        check(
            "区分默认与场景预选",
            "q('[data-default-cap=text]').textContent.includes('deepseek-flash') && slot('scene_prompt').value==='local|ollama|qwen3:8b'",
        )
        check(
            "位置不支持预选",
            "slot('scene_prompt').querySelector('option[value^=remote]').disabled",
        )
        check("能力缺项", "pRow('character_variant').innerText.includes('清单缺能力')")
    js("fire('[data-resolve=scene_prompt]')")
    check("候选打开", "q('#mc-resolve-body')?.innerText.includes('DeepSeek Flash')")
    if case == "ok":
        shot("场景候选-1440")
        lib.size(c, 390, 844, "night")
        if not old:
            check(
                "候选窄屏可操作",
                "onstage('[data-evidence],[data-use-candidate]') && q('#mc-resolve-body').scrollWidth<=q('#mc-resolve-body').clientWidth+1",
            )
        shot("场景候选-390")
        if old:
            lib.size(c, 1440, 900)
    if old:
        c.cmd("Page.navigate", url=bc.BASE + "/?before=1#models/3")
    else:
        check(
            "建议轨唯一",
            "qa('[data-role=suggested]').length===1 && qa('[data-role=other]').length===2 && q('[data-role=suggested]').innerText.includes('qwen3:8b')",
        )
        check(
            "备用独立且人工确认",
            "q('[data-role=fallback]').innerText.includes('逐次确认计费') && !q('[data-role=fallback] [data-use-candidate]')",
        )
        check(
            "远程不冒充本机",
            "qa('[data-role=other]')[1].innerText.includes('远程自建') && !qa('[data-role=other]')[1].querySelector('[data-use-candidate]')",
        )
        if case == "ok":
            lib.tap(c, "[data-role=suggested] [data-evidence]")
        else:
            js("fire('[data-role=suggested] [data-evidence]')")
    check("验证记录加载", "qa('#mc-val-rows .mc-val-slot').length===50")
    if old:
        views(".card:has(.mc-val-filterbar)", "验证记录", "")
        return
    check(
        "精确定位且只读一次",
        "reads.length===1 && reads[0].backend==='local' && reads[0].capability==='text' && reads[0].provider==='ollama' && reads[0].model==='qwen3:8b' && q('.mc-val-pager').innerText.includes('54 条') && !q('#mc-val-rows').innerText.includes('同名云端记录')",
    )
    check(
        "目标机通过不能替代产物验收",
        "q('#mc-evidence').innerText.includes('未达生产可用') && q('#mc-evidence').innerText.includes('目标机已达标') && q('[data-evidence-kind=artifact_review]').innerText.includes('失败')",
    )
    if case == "ok":
        views(
            "#mc-validation",
            "验证记录",
            ".mc-val-scope select, .mc-val-scope .fv-pick-btn, [data-evidence-kind], #mc-val-older, [data-val-expand]",
        )
    if case == "ok":
        lib.size(c, 820, 1180)
        lib.tap(c, "[data-val-expand]")
        lib.tap(c, "#mc-val-older")
    else:
        js("fire('[data-val-expand]'); fire('#mc-val-older')")
    check(
        "更早一页仍精确",
        "reads.at(-1).backend==='local' && qa('#mc-val-rows .mc-val-slot').length===54",
    )
    check("追加历史不收起现有明细", "!!q('[data-val-expand][aria-expanded=true]')")
    js("fire('[data-evidence-kind=artifact_review]')")
    check(
        "筛选单条证据",
        "qa('#mc-val-rows .mc-val-slot').length===1 && q('#mc-val-rows').innerText.includes('结构化输出')",
    )
    js("fire('[data-val-expand]')")
    check(
        "长说明可展开且转义",
        "q('.mc-val-detail-cell.is-open .t-desc').innerText.includes('结束 <img>') && !q('#mc-val-rows img')",
    )
    js("window.failHistory=true; pick('#mc-val-backend','cloud')")
    check(
        "失败恢复四个定位条件",
        "q('#mc-val-backend').value==='local' && q('#mc-val-model').value==='qwen3:8b' && qa('#mc-val-rows .mc-val-slot').length===1",
    )
    js("window.failHistory=false; window.mismatch=true; fire('#mc-val-apply')")
    check("拒绝错页", "!!q('[data-val-retry]') && !q('#mc-val-rows .mc-val-slot')")
    js("window.mismatch=false; fire('[data-val-retry]')")
    check("重试恢复记录", "q('#mc-val-rows').innerText.includes('结构化输出')")
    js("fire('[data-evidence-kind=artifact_review]')")
    check(
        "再次点击清除单项筛选",
        "visible(q('#mc-val-older')) && !q('#mc-val-filter-kind').value",
    )
    js("window.pauseHistory=true; fire('#mc-val-reset')")
    check(
        "筛选中不允许旧游标",
        "window.resumeHistory && !q('#mc-val-older') && q('[data-evidence-route]').disabled",
    )
    js(
        "pick('#mc-val-track',[...q('#mc-val-track').options].find(o=>o.text.includes('deepseek-flash')).value)"
    )
    check(
        "生产通过可与目标机分离",
        "qa('#mc-val-rows .mc-val-slot').length===3 && q('#mc-evidence .green').textContent==='生产可用' && !q('#mc-evidence').innerText.includes('目标机已达标')",
    )
    js("window.resumeHistory(); window.pick('#mc-val-backend','local')")
    check(
        "无记录提示",
        "q('#mc-val-rows').innerText.includes('当前筛选条件下没有验证记录') && !q('[data-evidence-route]')",
    )
    js("fire('#mc-val-reset')")
    check(
        "重置回全库",
        "q('.mc-val-pager').innerText.includes('60 条') && !q('.mc-val-applied').innerText.trim() && !window.calls.length",
    )
    if case != "ok":
        return
    c.cmd("Page.navigate", url=bc.BASE + "/?edit=1#models/2")
    check(
        "重新进入策略", "location.search==='?edit=1' && window.q && !!q('#mc-policies')"
    )
    js("fire('[data-resolve=scene_prompt]')")
    check("可填入候选", "!!q('[data-use-candidate]')")
    js("fire('[data-use-candidate]')")
    check(
        "候选带入不直接保存",
        "slot('scene_prompt').value==='local|ollama|qwen3-vl:4b' && !saves.length && pRow('scene_prompt').innerText.includes('待保存') && q('#mc-resolve').hidden",
    )
    js("fire('[data-default-cap=text]')")
    check("离开保护", "q('[data-d-title]')?.innerText.includes('调用策略尚未保存')")
    js("fire('[data-d-cancel]');window.failSave=true;fire('#save-policies')")
    check(
        "保存失败保留输入",
        "saves.length===1 && q('#policy-error').textContent && slot('scene_prompt').value.endsWith('4b')",
    )
    check(
        "仅提交修改行",
        "saves[0].length===1 && saves[0][0].fallback_model==='deepseek-flash' && saves[0][0].enabled",
    )
    js(
        "window.failSave=false;window.holdSave=true;fire('#save-policies');fire('#save-policies')"
    )
    check(
        "提交互斥",
        "saves.length===2 && !!window.resumeSave && q('#save-policies').disabled",
    )
    js("window.resumeSave()")
    check(
        "保存重新读取",
        "visible(q('#save-policies')) && !q('.is-edited') && slot('scene_prompt').value.endsWith('4b') && slot('text_extraction').value==='retained'",
    )
    check(
        "没有意外写入",
        "calls.every(path=>path==='/api/model-policies') && calls.length===1 && saves.length===2 && !window.__errs.length",
    )

    js(
        "window.holdSave=false;pRow('character_bio').querySelector('[data-req=结构化输出]').click(); fire('#save-policies')"
    )
    check(
        "仅修改必需能力保留历史定位",
        "saves.length===3 && saves[2].length===1 && saves[2][0].suggested_mode==='' && saves[2][0].slot_model==='qwen3:8b' && visible(q('#save-policies')) && !q('.is-edited') && slot('character_bio').value==='retained' && !pRow('character_bio').querySelector('[data-req=结构化输出]').checked",
    )
    js("fire('[data-default-cap=text]')")
    check(
        "直达默认轨",
        "q('tr[data-engine-located] [data-f=model]')?.value==='deepseek-flash' && !window.__errs.length",
    )


MUTATIONS = [
    (
        "route-details.js",
        "const retained = !exact",
        "const retained = false",
        "保留旧建议及撤销档",
    ),
    (
        "route-details.js",
        "const isSuggestion = !backup && c === suggested;",
        "const isSuggestion = !backup;",
        "建议轨唯一",
    ),
    (
        "monitor-validation.js",
        "summary.production_ready ? '生产可用'",
        "true ? '生产可用'",
        "目标机通过不能替代产物验收",
    ),
    (
        "monitor.js",
        "root.querySelector('.mc-val-pager').textContent = '正在筛选…';",
        "// 旧游标继续保留",
        "筛选中不允许旧游标",
    ),
    (
        "monitor-validation.js",
        "row => matches(row, filters)",
        "row => true",
        "拒绝错页",
    ),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "web")
            if args.mutations
            else args.before
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, _), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            seed()
            if args.mutations:
                for i, (name, original, fault, label) in enumerate(MUTATIONS):
                    path = front / "js/views/models" / name
                    src = path.read_text()
                    assert src.count(original) == 1, original
                    try:
                        path.write_text(src.replace(original, fault))
                        exercise(c, i, None, False)
                    except AssertionError as err:
                        if err.args[0][0] != label:
                            raise
                        print("精确拦截", label, flush=True)
                    else:
                        raise AssertionError("漏拦 " + label)
                    finally:
                        path.write_text(src)
            exercise(c, "ok", args.screenshots, bool(args.before))


if __name__ == "__main__":
    main()
