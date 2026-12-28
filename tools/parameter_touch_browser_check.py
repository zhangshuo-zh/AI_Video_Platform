"""手机与平板参数定位。使用隔离空库和浏览器触屏事件，拦截路径写入及其他写请求。

默认验证当前前端。--baseline --frontend 原快照 记录相同操作在旧布局的定位成本。
--natural 保留新版布局但仅从原表单访问，记录点击和原本需要手动定位的次数。
定位成本以控件中心在当前视口内且无遮挡为准。需要额外居中时使用 scrollIntoView，
距离按绝对 CSS 像素求和，非手指滑动次数。三种路径都只查看清理预览，不执行扫描或清理。
--screens 另存实拍和分步记录，--mutations 在独立副本验证主要断言。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.update(
    FASTVIDEO_TEST_SKIP_ENV="1", FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_ALLOW_MOCK="1"
)
import production_browser_check as bc  # noqa: E402

A, B = "FASTVIDEO_RIFE_WEIGHTS", "FASTVIDEO_FASTMETAL_HOME"
DRAFT = '[data-locate="drafts"]'
RECORDER = (
    bc.FORM_RECORDER
    + """
window.taps=[]; window.puts=[]; window.problem=[]; window.failSecrets=false;
addEventListener('error',e=>problem.push(String(e.message)));
addEventListener('unhandledrejection',e=>problem.push(String(e.reason)));
addEventListener('click',event=>{ if(event.isTrusted)taps.push(event.target); },true);
const rawFetch=fetch, jsonReply=(body,status=200)=>new Response(JSON.stringify(body),{
  status,headers:{'Content-Type':'application/json'}
});
let rows;
window.fetch=async (url,opts={})=>{
  const u=new URL(url.url||url,location.href);
  if (u.origin!==location.origin) throw Error('拒绝外部请求');
  if ((opts.method||'GET')!=='GET'){
    if(opts.method!=='PUT'||!u.pathname.startsWith('/api/runtime-paths/')) throw Error('拒绝写入');
    const name=u.pathname.split('/').pop(), value=JSON.parse(opts.body).path;
    puts.push([name,value]);
    const row=rows.items.find(item=>item.env_name===name);
    if(!row||row.locked)throw Error('不能保存锁定或不存在的路径');
    return jsonReply({...rows,items:rows.items.map(item=>item!==row?item:
      {...row,saved_value:value,effective:value,source:'web'})});
  }
  if (u.pathname==='/api/secret-values' && failSecrets) return jsonReply({detail:'受控故障'},503);
  if (u.pathname==='/api/secret-values')return jsonReply({
    kek_ready:true,items:Array.from({length:8},(_,i)=>({env_name:'SAMPLE_'+(i+1)+'_TOKEN',present:false,source:'none'}))
  });
  const response=await rawFetch(url,opts);
  if(u.pathname!=='/api/runtime-paths')return response;
  rows=await response.json();
  rows.items=rows.items.map(({env_name,label,hint},i)=>({
    env_name,label,hint,locked:i===3,state:i===3?'ok':'unknown',detail:i===3?'':'还没配置',
    source:i===3?'env':'default',saved_value:'',effective:i===3?'/opt/locked':''
  }));
  return jsonReply(rows);
};
window.hit=el=>{
  if(!el||el.disabled)return false;
  const r=el.getBoundingClientRect(), x=r.left+r.width/2,y=r.top+r.height/2;
  return !!r.width && !!r.height && el.contains(document.elementFromPoint(x,y));
};
window.settle=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))));
"""
)


def scenario(c, width, height, theme, screens, baseline, natural):
    tag = f"{width}x{height}-{theme}"
    touch = width < 1400
    enhanced = touch and not baseline and not natural
    trace = []
    js = c.eval

    def wait(condition):
        assert bc.wait_for(c, condition, timeout=8) is True, (tag, condition, js("window.problem"))

    def screenshot(label):
        if screens:
            bc.capture(c, screens, f"{tag}-{label}", delay=70)

    def tap(selector, *, allow_scroll=False):
        sel = json.dumps(selector)
        js("settle()")
        before = js("scrollY")
        if not js(f"hit(q({sel}))"):
            assert allow_scroll, (
                tag,
                "target hidden",
                selector,
                js(f"q({sel})?.getBoundingClientRect().toJSON()"),
            )
            js(f"q({sel}).scrollIntoView({{block:'center'}});settle()")
        assert js(f"hit(q({sel}))"), (tag, "center covered", selector)
        aligned = js("scrollY")
        point = js(f"""(()=>{{
          const el=window.target=q({sel}),r=el.getBoundingClientRect();
          window.taps=[];
          return {{x:r.x+r.width/2,y:r.y+r.height/2}};
        }})()""")
        c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
        c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        wait("taps.length===1 && target.contains(taps[0])")
        js("settle()")
        trace.append(
            dict(action=selector, alignment=aligned - before, auto=js("scrollY") - aligned)
        )

    def pick(group, label):
        tap(f'[data-locate="{group}"]')
        wait("!!q('.parameter-index[open]')")
        if group == "paths":
            assert js("qa('.parameter-options button').length===qa('tr[data-rp]').length"), (
                "pathCount"
            )
            screenshot("index")
        index = js(
            "qa('.parameter-options button').findIndex(b=>b.firstChild.textContent==="
            + json.dumps(label)
            + ")"
        )
        assert index >= 0, (tag, "unknown item", label)
        tap(f".parameter-options button:nth-child({index + 1})")
        wait("!q('.parameter-index[open]')")

    c.cmd("Emulation.setTouchEmulationEnabled", enabled=touch, maxTouchPoints=5)
    bc.viewport(c, width, height)
    previous = js(f"localStorage.setItem('fv.theme','{theme}');performance.timeOrigin")
    c.cmd("Page.reload", ignoreCache=True)
    # 等新文档就绪，避免在销毁中的执行上下文里读取上一档尺寸的控件。
    bc.mc.wait_document(c, "system-config/2", "#mc-runtime-paths", previous)
    wait("!!q('#mc-secret-values')")
    assert js("document.documentElement.dataset.theme") == theme, tag
    js("document.fonts.ready.then(settle)")
    assert not js("document.documentElement.scrollWidth>innerWidth"), (tag, "page overflow")
    assert js("!!q('.parameter-locator')?.offsetWidth") == (touch and not baseline), (
        tag,
        "visibility",
    )
    start_height = js("document.documentElement.scrollHeight")
    screenshot("page")
    if not touch:
        return {"device": tag, "height": start_height}
    for name in (A, B):
        field = f'[data-rp-input="{name}"]'
        label = js(f"q('[data-rp={name}] b').textContent")
        if enhanced:
            pick("paths", label)
            screenshot(name)
            assert js(f"hit(q('{field}'))"), "pathTarget"
            assert js(f"document.activeElement===q('{field}')"), "editFocus"
        else:
            tap(field, allow_scroll=True)
        c.cmd("Input.insertText", text="/draft/" + name)
        wait(f"q('{field}').value==='/draft/{name}'")
        if enhanced:
            assert js(f"hit(q('[data-rp-save={name}]'))"), "saveVisible"
    screenshot("draft")
    if enhanced:
        assert js(f"q('{DRAFT}').textContent==='未保存 2'"), "draftCount"
        tap('[data-locate="gc"]')
        assert js("hit(q('#gc-scan-btn')) && !puts.length"), "gcJump"
    else:
        js("q('#gc-scan-btn').scrollIntoView({block:'center'});settle()")
        trace.append(
            dict(
                action="gc",
                alignment=js("scrollY") - sum(x["auto"] + x["alignment"] for x in trace),
                auto=0,
            )
        )
    if enhanced:
        tap(DRAFT)
        assert js(f"hit(q('[data-rp-input={B}]'))"), "draftTarget"
    tap(f'[data-rp-save="{B}"]', allow_scroll=not enhanced)
    wait(f"q('[data-rp={B}] code').textContent==='/draft/{B}'")
    assert js(f"q('[data-rp-input={A}]').value==='/draft/{A}' && puts.length===1"), "sibling"
    if enhanced:
        assert js(f"q('{DRAFT}').textContent==='未保存 1'"), "freshDraft"
        tap(DRAFT)
    tap(f'[data-rp-save="{A}"]', allow_scroll=not enhanced)
    wait(f"q('[data-rp={A}] code').textContent==='/draft/{A}'")
    assert js("puts") == [[B, "/draft/" + B], [A, "/draft/" + A]], "writes"
    if enhanced:
        assert js(f"q('{DRAFT}').hidden"), "allSaved"
    key = js("qa('tr[data-sv]').at(-1).dataset.sv")
    if enhanced:
        pick("secrets", key)
        assert js(f"hit(q('[data-sv-edit={key}]'))"), "keyTarget"
    tap(f'[data-sv-edit="{key}"]', allow_scroll=not enhanced)
    assert js(f"q('dialog[open] input[type=password]')?.dataset.svInput==='{key}'"), (
        "secretIdentity"
    )
    tap("dialog[open] [data-act=cancel]", allow_scroll=True)
    assert js("!q('[data-sv-input]') && puts.length===2 && !problem.length"), (tag, js("problem"))
    if enhanced and width == 390:
        # 失败卡与视口连续变更。此段不计入定位成本。
        extra(c)
    return {
        "device": tag,
        "height": start_height,
        "taps": len(trace) - (not enhanced),
        "alignmentCount": sum(bool(x["alignment"]) for x in trace),
        "alignmentPx": sum(abs(x["alignment"]) for x in trace),
        "autoPx": sum(abs(x["auto"]) for x in trace),
        "trace": trace,
    }


def extra(c):
    js = c.eval
    js("""(async ()=>{
      window.draw=async()=>{ await (await import('/js/router.js')).renderView('system-config',{sub:2}); };
      window.userStore=(await import('/js/store.js')).store;
      window.failSecrets=true;
      await draw();
    })()""")
    assert js("q('[data-retry]') && !q('[data-locate=secrets]').hasAttribute('aria-haspopup')"), (
        "errorTarget"
    )
    js("""const input=q('[data-rp-input=FASTVIDEO_RIFE_WEIGHTS]');
        input.value='/retry/draft'; input.dispatchEvent(new Event('input',{bubbles:true}));
        q('[data-locate=secrets]').click();settle()""")
    assert js("hit(q('[data-retry]')) && !q('dialog[open]')"), "retryVisible"
    js("failSecrets=false;q('[data-retry]').click()")
    assert bc.wait_for(c, "q('[data-locate=secrets]').getAttribute('aria-haspopup')==='dialog'"), (
        "retryPanel"
    )
    assert js(
        "input.isConnected && input.value==='/retry/draft' && qa('.parameter-locator').length===1"
    ), "sameDraft"
    js("q('[data-locate=paths]').click()")
    assert js("!q('.parameter-index').textContent.includes('/retry/')"), "noValueInIndex"
    js("q('[data-parameter=FASTVIDEO_MLX_VIDEO_MODEL]').click();settle()")
    assert js(
        "document.activeElement.dataset.rp==='FASTVIDEO_MLX_VIDEO_MODEL' && !q('[data-rp-input=FASTVIDEO_MLX_VIDEO_MODEL]')"
    ), "lockedPath"
    js(
        "q('[data-locate=paths]').click();q('[data-parameter=FASTVIDEO_RIFE_WEIGHTS]').click();settle()"
    )
    assert js("document.activeElement===input && input.value==='/retry/draft'"), "targetEdit"
    for w, h in [(390, 400), (844, 390), (834, 1194), (1194, 834), (390, 844)]:
        bc.viewport(c, w, h)
        js("settle()")
        assert js(
            "document.activeElement===input && input.value==='/retry/draft' && document.documentElement.scrollWidth<=innerWidth"
        ), ("rotateDraft", w, h)
        assert js("hit(input) && hit(q('[data-rp-save=FASTVIDEO_RIFE_WEIGHTS]'))"), "resizeEdit"
        js("q('[data-locate=drafts]').click();settle()")
        assert js("hit(input) && hit(q('[data-rp-save=FASTVIDEO_RIFE_WEIGHTS]'))"), (
            "rotateSave",
            w,
            h,
            js(
                "[input.getBoundingClientRect().toJSON(),q('#toast-host')?.getBoundingClientRect().toJSON(),innerHeight]"
            ),
        )
        js("input.focus({preventScroll:true})")
    js("""(async()=>{
      userStore.permissions=userStore.permissions.filter(x=>x!=='system:config');await draw();
    })()""")
    assert js(
        "q('#view-root').innerText.includes('参数管理需要系统配置权限') && !q('.parameter-locator,.parameter-index,[data-rp-input],dialog[open]') && !problem.length"
    ), "permission"
    print("PASS retry, locked path, 5 resizes preserving draft and focus, no unauthorized locator")


MUTATIONS = (
    ("reveal(current);", "void current;", "resizeEdit"),
    (" || latest, true);", " || latest, false);", "editFocus"),
    ("changes.observe(host, { childList: true });", "/* no card observer */", "freshDraft"),
    ("return jump(next);", "return jump(rows.at(-1));", "draftTarget"),
    ("if (!host?.querySelector('.mt-card')) return;", "if (!host) return;", "permission"),
)


def mutate():
    for old, new, reason in MUTATIONS:
        with bc.mutated_frontend("js/ui/parameter-locator.js", old, new) as frontend:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(Path(__file__).resolve()),
                    "--quick",
                    "--frontend",
                    str(frontend),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            assert result.returncode and f"AssertionError: {reason}" in result.stderr, (
                reason,
                result.stdout,
                result.stderr,
            )
            print("RED", reason, flush=True)
    subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--quick"], check=True, timeout=120
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--natural", action="store_true")
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--alternate", action="store_true", help="互换明暗主题后再测")
    args = parser.parse_args()
    if args.mutations and (
        args.quick or args.baseline or args.natural or args.frontend != bc.mc.H.FRONTEND
    ):
        parser.error("--mutations 只接受全量当前前端，可同时指定 --screens")
    if not __debug__:
        parser.error("禁止关闭断言")
    cases = [
        (390, 844, "day"),
        (834, 1194, "night"),
        (1194, 834, "day"),
        (320, 568, "night"),
        (844, 390, "night"),
        (768, 1024, "day"),
        (1024, 768, "night"),
        (1366, 1024, "day"),
        (1440, 900, "day"),
    ]
    if args.alternate:
        cases = [(w, h, "night" if theme == "day" else "day") for w, h, theme in cases]
    with bc.isolated_browser(RECORDER, frontend=args.frontend.resolve()) as (c, _):
        previous = c.eval("performance.timeOrigin")
        c.cmd("Page.navigate", url=bc.BASE + "/#system-config/2")
        bc.mc.wait_document(c, "system-config/2", "#mc-runtime-paths", previous, timeout=12)
        rows = []
        for case in cases[:1] if args.quick else cases:
            row = scenario(c, *case, args.screens, args.baseline, args.natural)
            rows.append(row)
            print("PASS", {k: v for k, v in row.items() if k != "trace"}, flush=True)
        if args.screens:
            (args.screens / "result.json").write_text(
                json.dumps(rows, indent=2, ensure_ascii=False)
            )

    if args.mutations:
        mutate()


if __name__ == "__main__":
    main()
