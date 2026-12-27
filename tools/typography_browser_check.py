"""真实项目的双主题文字层级与对比度门禁。仅本地临时库，无生成任务。"""

import argparse
import json
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "notice": (
        "css/app.css",
        ".bell-item .bm{font:var(--ui-meta);",
        ".bell-item .bm{font-size:11px;",
        "通知时间",
    ),
    "option": (
        "css/app.css",
        ".fv-pick-opt:disabled{color:var(--ink-3);-webkit-text-fill-color:currentColor;opacity:1;",
        ".fv-pick-opt:disabled{opacity:.45;",
        "禁用选项对比度",
    ),
    "opacity": (
        "css/app.css",
        ".as-item.is-decided{background:",
        ".as-item.is-decided{opacity:.72;background:",
        "入库来源对比度",
    ),
    "font": (
        "css/app.css",
        ":where(button,input,select,textarea,optgroup) {font-family:inherit;",
        ":where(button,input,select,textarea,optgroup) {font-family:Arial;",
        "导航字体",
    ),
    "size": (
        "css/app.css",
        ".dsr-peek{position:absolute;",
        ".dsr-peek{font-size:10px!important;position:absolute;",
        "稿件状态字号",
    ),
    "heading": (
        "css/cut.css",
        "gap:11px;letter-spacing:.018em;font-weight:700",
        "gap:11px;letter-spacing:.018em;font-weight:400",
        "页标题字重",
    ),
    "line": (
        "css/app.css",
        ".ag-tpl-item p{margin:0;font:var(--ui-body);line-height:1.65;",
        ".ag-tpl-item p{margin:0;font:var(--ui-body);line-height:1.1;",
        "编排说明行高",
    ),
}


def seed(token):
    import notifications
    from repositories.content import assets
    from repositories.extraction import runs
    from repositories.jobs import jobs

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    admin = bc.mc._admin_id()
    pid = create("/api/projects", name="灯下 · 文字校样")
    base = f"/api/projects/{pid}"
    eid = create(base + "/episodes", title="纸灯")
    sid = create(
        f"/api/episodes/{eid}/shots", summary="提灯", prompt="纸灯", duration=2
    )
    doc = create(
        base + "/documents", kind="novel", title="原文", content="一盏纸灯亮起来。"
    )
    create(
        base + "/documents",
        kind="script",
        episode_id=eid,
        title="场记",
        content="纸灯亮起。",
    )
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    aid = assets.create(pid, "prop", "纸灯", "", "素白纸灯")["id"]
    # 仅写历史样例，不启动 Worker。
    job = jobs.create(
        {
            "project_id": pid,
            "capability": "text",
            "kind": "text",
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "mock",
            "created_by": admin,
        }
    )
    assert jobs.claim_next("type-fixture", 60)["id"] == job["id"]
    jobs.succeed(job["id"], "type-fixture", "校样", [], 0)
    run = runs.create_run(
        project_id=pid,
        doc_id=doc,
        job_id=job["id"],
        doc_title="原文",
        base_version="v0",
        content_hash="h0",
        model_code="mock",
        prompt_version="p1",
        created_by=admin,
    )["id"]
    runs.insert_items(
        run,
        [
            {
                "kind": "prop",
                "payload": {
                    "name": "纸灯",
                    "summary": "灯",
                    "consistency_prompt": "素白纸灯",
                },
                "evidence": {"quote": "纸灯", "start": 2, "end": 4},
            }
        ],
    )
    runs.set_status(run, "done", "校样", materialized=True)
    item = runs.items(run)[0]["id"]
    assert runs.decide(item, "accepted", admin, aid)
    notifications.emit(
        kind="job_failed", audience=f"project:{pid}", title="校样作业待核对"
    )
    return sid, item


# 仅测有确定纯色底的前景。子树整体透明度须在文字和底色合成后作用于两者。
PROBE = (
    bc.FORM_RECORDER
    + r"""
window.paintRatio = el => {
 const css=getComputedStyle;
 const rgb=s=>{
   if(!/^rgba?\(/.test(s))throw Error('需要实色样本 '+s);
   return s.match(/[.0-9]+/g).map(Number);
 };
 const mix=(a,b,t)=>a.slice(0,3).map((v,i)=>v*t+b[i]*(1-t));
 const lum=a=>a.reduce((s,n,i)=>s+[.2126,.7152,.0722][i]*
   (n<=10.31475?n/3294.6:((n/255+.055)/1.055)**2.4),.05);
 const chain=[];
 const ancestors=[];
 for(let p=el;p;p=p.parentElement)ancestors.push(p);
 // 附近即使有不透明底色，也要向外包含整组降透明度的祖先与它的底色。
 const faded=ancestors.findLastIndex(p=>Number(css(p).opacity)<1);
 for(const [index,p] of ancestors.entries()){
   const s=css(p),color=rgb(s.backgroundColor);
   if(s.backgroundImage!=='none')throw Error('不能按纯色计算渐变或图片');
   chain.push({color,opacity:Number(s.opacity)});
   if((color[3]??1)===1&&index>faded)break;
 }
 const blend=fg=>{
   let bg=[255,255,255];
   const fades=[];
   for(const {color,opacity} of [...chain].reverse()){
     if(opacity<1)fades.unshift([opacity,bg]);
     bg=mix(color,bg,color[3]??1);
   }
   const ink=rgb(css(el).webkitTextFillColor);
   if(fg)bg=mix(ink,bg,ink[3]??1);
   for(const [opacity,parent] of fades)bg=mix(bg,parent,opacity);
   return lum(bg);
 };
 const a=blend(true),b=blend(false);
 return Math.max(a/b,b/a);
};
window.typeRow=sel=>{
 const e=q(sel);if(!e?.getClientRects().length)throw Error('未显示 '+sel);
 const s=getComputedStyle(e);
 return {font:s.fontFamily,size:parseFloat(s.fontSize),weight:Number(s.fontWeight),
   line:parseFloat(s.lineHeight),clipped:e.scrollWidth>e.clientWidth+1&&e.clientWidth>0};
};
window.visitType=async(id,options)=>{
 const {renderView}=await import('/js/router.js');
 if(!await renderView(id,options))throw Error('未打开 '+id);
 await document.fonts.ready;
 await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
 const group=q('.view.on');
 await Promise.allSettled(group.getAnimations({subtree:true}).filter(a=>{
   const t=a.effect.getTiming();return t.iterations===1&&t.duration<400;
 }).map(a=>a.finished));
 return document.body.dataset.view;
};
"""
)


def menu_text(c):
    js = c.eval
    js("q('#bell-btn').click()")
    stamp = "#bell-menu:not([hidden]) .bell-item.unread .bm"
    assert bc.wait_for(c, f"!!q('{stamp}')")
    label = js(f"typeRow('{stamp}')")
    stamp_ratio = js(f"paintRatio(q('{stamp}'))")
    js("q('#bell-btn').click()")
    js("q('[data-ag-new]').click()")
    assert bc.wait_for(
        c, "!!q('#ag-scene')?.closest('.fv-pick')?.querySelector('button')"
    )
    # 数据仅存在于临时对话框，走产品实际的菜单绘制路径，退出时取消编排。
    js("""(()=>{
      const select=q('#ag-scene'), extra=new Option('不可用的配置','disabled');
      extra.disabled=true;select.add(extra);
      const button=select.closest('.fv-pick').querySelector('button');
      button.scrollIntoView({block:'center',behavior:'instant'});
      button.click();
    })()""")
    opt = ".fv-pick-list:not([hidden]) .fv-pick-opt:disabled"
    assert bc.wait_for(c, f"!!q('{opt}')")
    ratio = js(f"paintRatio(q('{opt}'))")
    js(
        "q('#ag-scene').closest('.fv-pick').querySelector('button').click(); q('[data-ag-close]').click()"
    )
    print(
        "通知时间字号、对比度与禁用菜单对比度",
        label["size"],
        round(stamp_ratio, 2),
        round(ratio, 2),
        flush=True,
    )
    assert label["size"] >= 12 and not label["clipped"] and stamp_ratio >= 4.5, (
        "通知时间"
    )
    assert ratio >= 4.5, "禁用选项对比度"


def check(c, sid, item):
    js = c.eval

    def visit(page, **options):
        assert js(f"visitType('{page}',{json.dumps(options)})") == page
        title = js("typeRow('.view.on .page-head h1')")
        assert title["weight"] == 700, "页标题字重"
        assert title["line"] >= title["size"] * 1.25 and not title["clipped"], (
            page,
            title,
        )
        assert js("document.documentElement.scrollWidth<=innerWidth+1"), page
        return (title["size"], title["line"])

    for width, height in [(1440, 900), (390, 844), (820, 1180), (2560, 1440)]:
        bc.viewport(c, width, height)
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=width <= 820)
        for theme in ("day", "night"):
            js(f"document.documentElement.dataset.theme='{theme}'")
            titles = [visit("production")]
            if width > 820:
                assert js(
                    "typeRow('#nav .nav-item').font===typeRow('.view.on').font"
                ), "导航字体"
            titles.append(visit("shot", param=str(sid)))
            titles.append(visit("agents", sub=0))
            p = js("typeRow('.ag-tpl-item p')")
            assert p["size"] >= 14 and p["line"] >= 1.5 * p["size"], "编排说明行高"
            menu_text(c)
            titles.append(visit("writing", sub=1))
            labels = js(
                "qa('.dsr-peek').map(el=>[parseFloat(getComputedStyle(el).fontSize),paintRatio(el)])"
            )
            assert len(labels) == 2 and min(n for n, _ in labels) >= 12, "稿件状态字号"
            assert min(r for _, r in labels) >= 4.5, "稿件状态对比度"
            titles.append(visit("assets", sub=2))
            # 校对页先挂载标题，再按批次读取资产、文稿和候选。等待明确的读取结束信号，
            # 保持原先的记录、字号、对比度和异常断言，不能用两帧动画代替接口完成。
            assert (
                bc.wait_for(c, """q('.xc-desk')?.getAttribute('aria-busy')==='false'""")
                is True
            ), "提取校对读取未完成"
            row = f"#as-item-{item}.is-decided"
            assert js(f"q('{row} .as-quote')?.innerText.includes('纸灯')"), (
                "入库记录缺失"
            )
            # 卡片下面是页面渐变。不能把整张卡片半透明后按假定的纯色底折算。
            # 先验证已处理项不整体淡化，再按原标准逐一测量文字和标签。
            assert js(f"getComputedStyle(q('{row}')).opacity === '1'") is True, (
                "入库来源对比度"
            )
            ratios = js(
                f"""['.as-quote','.as-quote .t-dim','.as-item-head .chip'].map(s=>paintRatio(q('{row} '+s)))"""
            )
            assert min(ratios) >= 4.5, "入库来源对比度"
            assert len(set(titles)) == 1, titles
            assert js("document.documentElement.dataset.theme") == theme
            assert not js("window.__errs?.length"), js("window.__errs")
            print(
                theme,
                width,
                titles[0],
                "最小对比度",
                round(min(*ratios, *(r for _, r in labels)), 2),
                flush=True,
            )


def main():
    if not __debug__:
        raise RuntimeError("文字验收需要启用断言")
    parser = argparse.ArgumentParser()
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--mutation", choices=MUTATIONS)
    opts.add_argument("--frontend", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    ctx = bc.mutated_frontend(*change[:3]) if change else nullcontext(args.frontend)
    with (
        ctx as root,
        bc.isolated_browser(PROBE, frontend=root) as (c, token),
        closing(c.s),
    ):
        sid, item = seed(token)
        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#production")
        assert bc.wait_for(c, "!!q('#pb-episode')", 8)
        try:
            check(c, sid, item)
        except AssertionError as exc:
            if not change or str(exc) != change[3]:
                raise
            print("已拦截", exc)
        else:
            assert not change, "变异未检出"
            print("双主题层级及可读性通过")


if __name__ == "__main__":
    main()
