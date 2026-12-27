"""隔离模型仓库。仅登记临时元数据，下载与安装命令只生成文本，不执行。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + """
window.put=(s,v)=>{let el=q(s);el.value=v;el.dispatchEvent(new Event(el.tagName==='SELECT'?'change':'input',{bubbles:true}))};
window.priorFetch=window.fetch;
window.blocks=[]; window.paths=[];
window.fetch=async(input,init)=>{
 const {pathname:path,origin}=new URL(input.url||input,location.href);
 if(origin!==location.origin || /(?:^|\\/)(?:probe|start|download|install|check|sync)(?:\\/|$)/.test(path)) {
   blocks.push(path); throw Error('验收禁止联网、探测、安装或启动实例');
 }
 const mock=(v,status=200)=>new Response(JSON.stringify(v),{status,headers:{'Content-Type':'application/json'}});
 if(path==='/api/runtime-paths'){
   paths.push(init.signal);
   if(window.pausePath) await new Promise(r=>window.resumePath=r);
   if(window.failPath) return mock({detail:'测试读取失败'},503);
   return mock({items:[
     {env_name:'FASTVIDEO_FASTMETAL_HOME',effective:'/Library/Studio/fastmetal'},
     {env_name:'FASTVIDEO_MFLUX_HOME',effective:'/Library/Studio/mflux',locked:true,state:'ok'},
     {env_name:'FASTVIDEO_MFLUX_BIN',effective:window.badPath?'https://invalid.test/?sig=private':'/Library/Studio/bin/mflux-generate',state:'ok'}
   ],worker_needs_restart:false});
 }
 if(path==='/api/providers/available' && window.fixtureRoute){
   if(window.pauseRoute) await new Promise(r=>window.resumeRoute=r);
   if(window.failRoute) return mock({detail:'测试路由失败'},503);
   return mock([{backend:'local',capability:'image',provider:'mflux',model:'flux1-schnell',health_state:'ok'}]);
 }
 if(path.startsWith('/api/models/') && init?.method==='PATCH' && window.pausePatch){
   window.patchCount=(window.patchCount||0)+1;
   await new Promise(r=>window.resumePatch=r);
   if(window.failPatch) return mock({detail:'模拟登记保存失败'},422);
   return mock({ok:true});
 }
 return priorFetch(input,init);
};
window.rows=()=>qa('.repo-row').filter(r=>r.style.display!=='none');
window.repo=s=>q('.repo-row'+s);
window.localRow=()=>repo('[data-key="mflux/flux1-schnell"][data-source="local"]');
window.remoteRow=()=>repo('[data-key="mflux/flux1-schnell"][data-source="remote"]');
window.guide=()=>q('[data-repo-setup]');
window.openGuide=r=>r.querySelector('[data-model-setup]').click();
window.file=(value,sha='A1'.repeat(32))=>{put('[data-file-name]',value);put('[data-file-sha]',sha)};
window.preview=()=>!q('[data-file-preview]').hidden && q('[data-file-command]').value;
window.flip=()=>q('[data-reset-models]').click();
window.fit=()=>['#view-root','.ml-library','.ml-scroll','.ml-layout','.repo-setup',
  '.repo-setup li > div','.repo-row','.repo-row td','.repo-row button','.ml-layout .filters','.ml-library .card-head',
  '.ml-library .ml-caps button','.repo-quick-links','.ml-layout .ml-desk button'].flatMap(s=>qa(s))
  .filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1).map(el=>[el.className,el.scrollWidth-el.clientWidth]).slice(0,3);

"""
)
SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (844, 390, "night"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def seed(token):
    from repositories.model_center import model_center

    pid = bc.api(
        "/api/projects", token, "POST", {"name": "暮光之城", "art_style": "2d"}
    )["id"]
    bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "灯塔下的巡游"})
    for backend, provider, model, name, enabled in (
        ("local", "mflux", "flux1-schnell", "港湾速写", True),
        ("remote", "mflux", "flux1-schnell", "港湾速写", True),
        ("local", "draw_things", "noobai-xl-epsilon-11", "手绘夜景", False),
        ("local", "retired-engine", "retired-tier", "旧版留档", True),
    ):
        model_center.create(
            dict(
                capability="image",
                backend=backend,
                provider=provider,
                source=backend,
                model_code=model,
                engine_code=provider,
                display_name=name,
                enabled=enabled,
                version="v1.6",
                created_by=bc.mc._admin_id(),
            )
        )
    result = bc.api("/api/models", token)
    print(
        [
            (r["provider"], r["model_code"], r["backend"], r["status"])
            for r in result["items"]
            if r["registered"]
        ]
    )
    print("隔离模型档数", len(result["items"]))
    return pid


def wait(c, expr):
    if bc.wait_for(c, "Boolean(" + expr + ")", 8) is not True:
        raise AssertionError(
            (expr, c.eval("[location.hash,window.__errs,window.blocks]"))
        )


def launch(c, case):
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?repo={case}#models/0")
    wait(c, f"location.search==='?repo={case}' && !!window.q && !!q('[data-try]')")
    c.eval("flip()")


def check_repo(c, case, folder, before=False):
    js = c.eval
    launch(c, case)

    def cap(scene):
        bc.capture(c, folder, ("仓库-改前-" if before else "仓库-改后-") + scene, 180)

    for w, h, theme in SIZES:
        lib.size(c, w, h, theme)
        js("q('#view-root').scrollTop=0;q('.ml-scroll').scrollTop=0;scrollTo(0,0)")
        print(
            w,
            js("""[document.documentElement.scrollWidth-innerWidth, q('#view-root').scrollWidth-q('#view-root').clientWidth,
            q('.ml-scroll').clientHeight,qa('.repo-row').filter(r=>r.getBoundingClientRect().bottom<=Math.min(innerHeight,q('.ml-scroll').getBoundingClientRect().bottom)).length]"""),
        )
        cap(str(w))
        if not before:
            if js("fit().length===0") is not True:
                raise AssertionError((w, js("fit()")))
            if w <= 860:
                assert (
                    js(
                        "qa('.ml-library .btn,.ml-library .ml-name').filter(visible).every(b=>b.getBoundingClientRect().height>=39.9)"
                    )
                    is True
                ), w
    if before:
        return
    lib.size(c, 1440, 900)
    functional(c, cap)


def functional(c, cap=None):
    js = c.eval

    def expect(label, expr):
        if js("Boolean(" + expr + ")") is not True:
            print("FAIL", label, expr, js("[location.hash,window.__errs,blocks]"))
            raise AssertionError(label)
        if cap:
            print("PASS", label)

    js("put('#repo-search','MFLux   港湾 v1.6')")
    expect(
        "多词跨字段搜索",
        "rows().length===2 && rows().includes(localRow()) && rows().includes(remoteRow())",
    )
    js("put('#repo-source','remote');put('#repo-state','unverified')")
    expect("筛选联动", "rows().length===1 && rows()[0]===remoteRow()")
    js("put('#repo-state','disabled')")
    expect("空结果", "!rows().length && visible(q('.ml-none'))")
    js("flip();put('#repo-state','disabled')")
    expect("状态筛选", "rows().length===1 && rows()[0].dataset.state==='disabled'")
    js("q('[data-stlink=attention]').click()")
    expect(
        "概览临时视图",
        "visible(q('[data-repo-temporary]')) && !q('#repo-state').value && rows().length===4",
    )
    js("put('#repo-search','ComfyUI')")
    expect(
        "编辑解除临时视图", "!visible(q('[data-repo-temporary]')) && rows().length>=2"
    )
    js("put('#repo-search','没有此档');put('#ml-prompt','海面闪烁的灯塔')")
    js(
        "window.focusRepo=null; import('/js/views/models/repo.js').then(m=>window.focusRepo=(row)=>m.focusRepository(q('#view-root'),row))"
    )
    wait(c, "!!window.focusRepo")
    expect(
        "失配不回落",
        "!focusRepo({capability:'image',backend:'remote',provider:'mflux',model_code:'retired'}) && !rows().length",
    )
    expect(
        "四维精确定位",
        """focusRepo({capability:'image',backend:'local',provider:'mflux',model_code:'flux1-schnell'})
      && localRow().dataset.choice==='A' && localRow().contains(document.activeElement) && rows().includes(localRow())""",
    )
    js(
        "remoteRow().querySelector('[data-compare]').click();q('[data-column=\"1\"] [data-model-setup]').click()"
    )
    expect(
        "自建无独立默认轨",
        """guide().dataset.mode==='remote' && !q('[data-setup-action=route]')
      && !q('[data-file-name]') && guide().textContent.includes('自建登记没有独立默认轨') && !paths.length""",
    )
    js("q('[data-setup-action=back]').click()")
    expect(
        "对照保留",
        "q('#ml-prompt').value==='海面闪烁的灯塔' && !!q('[data-try=B]:disabled') && remoteRow().dataset.choice==='B'",
    )
    js("openGuide(repo('[data-state=registration_only]'))")
    expect(
        "清单缺档",
        "guide().dataset.mode==='orphan' && !q('[data-setup-action=route]') && !q('[data-file-name]')",
    )
    js("openGuide(repo('[data-key^=comfyui]'))")
    expect(
        "服务实例接入",
        "guide().dataset.mode==='service' && !!q('[data-setup-action=instances]') && !q('[data-file-name]')",
    )
    js(
        "openGuide(qa('.repo-row[data-source=cloud]').find(r=>r.dataset.state==='manifest_only'))"
    )
    expect(
        "云端密钥分离",
        "guide().dataset.mode==='cloud' && !!q('[data-setup-action=settings]') && !q('[data-file-name]') && !paths.length",
    )
    js("window.pausePath=true;openGuide(localRow())")
    wait(c, "!!window.resumePath")
    js("pausePath=false;openGuide(remoteRow());resumePath()")
    expect(
        "跨档取消目录请求",
        "paths[0].aborted && guide().dataset.mode==='remote' && !q('[data-setup-path]')",
    )
    js("window.failPath=true;openGuide(localRow())")
    wait(c, "q('[data-setup-path]')?.textContent.includes('失败')")
    js("window.failPath=false;window.badPath=true;openGuide(localRow())")
    wait(c, "q('[data-setup-path]')?.textContent.includes('FASTVIDEO_MFLUX_BIN')")
    expect(
        "屏蔽误填链接",
        "!guide().textContent.includes('sig=private') && guide().textContent.includes('核对本地路径')",
    )
    js("window.badPath=false;openGuide(repo('[data-key*=fastmetal-5b]'))")
    wait(c, "q('[data-setup-path]')?.textContent.includes('/Library/Studio/fastmetal')")
    expect(
        "大档目录独立",
        "guide().textContent.includes('FastMetal-5B-QAD') && !guide().textContent.includes('FASTVIDEO_FASTMETAL_MODEL')",
    )
    js("openGuide(repo('[data-key*=fastmetal-1]'))")
    wait(c, "q('[data-setup-path]')?.textContent.includes('/Library/Studio/fastmetal')")
    expect(
        "小档目录覆盖",
        "guide().textContent.includes('FastMetal-1.3B-QAD') && guide().textContent.includes('FASTVIDEO_FASTMETAL_MODEL')",
    )
    js("openGuide(localRow())")
    wait(c, "q('[data-setup-path]')?.textContent.includes('/Library/Studio/')")
    expect(
        "目录按环境变量定位",
        """guide().textContent.includes('环境变量优先') && guide().textContent.includes('/Library/Studio/bin/mflux-generate') && guide().textContent.includes('mflux-community/flux-1-schnell-mflux-q4')
    && guide().textContent.includes('/Library/Studio/mflux') && !guide().textContent.includes('fastmetal')
    && !!q('[data-setup-action=route]') && !!q('[data-setup-action=history]')""",
    )
    js("q('.repo-command summary').click();file('flux-演示.safetensors')")
    expect(
        "命令完整且未执行",
        """preview()===`app/backend/.venv/bin/python tools/receive_model.py 'flux-演示.safetensors' ${'a1'.repeat(32)} < "$HOME/Downloads/flux-演示.safetensors"`""",
    )
    # 两种复制结果均使用页内替身，绝不改动系统剪贴板。
    assert (
        js("""Object.defineProperty(navigator,'clipboard',{value:{mock:true,writeText:async value=>{
      if(window.denyCopy) throw Error('not permitted');
      window.lastCopy=value;
    }}});navigator.clipboard.mock===true""")
        is True
    )
    js("q('[data-copy-command]').click()")
    wait(c, "q('[data-file-note]').textContent.includes('已复制')")
    expect("复制仅生成的命令", "window.lastCopy===preview()")
    js("window.denyCopy=true;q('[data-copy-command]').click()")
    wait(c, "q('[data-file-note]').textContent.includes('手动复制')")
    expect(
        "拒绝复制后可手动选择",
        """document.activeElement===q('[data-file-command]') && document.activeElement.selectionStart===0
      && document.activeElement.selectionEnd===preview().length""",
    )
    for name in [
        "a;echo",
        "$HOME",
        "a'c",
        "a`b",
        "-d",
        "a$(id)",
        "../a",
        "https://invalid?sig=x",
        "a" * 162,
        "a" + "演" * 90,
    ]:
        js(f"file({json.dumps(name)})")
        expect(
            "文件名白名单",
            "!preview() && !q('[data-file-command]').value && q('[data-file-name]').getAttribute('aria-invalid')==='true'",
        )
    expect(
        "不保存文件名或链接",
        """![localStorage,sessionStorage].some(s=>/flux-演示|sig=private|sig=x/.test(JSON.stringify(s)))""",
    )
    for digest in ["f" * 63, "F" * 65, "f" * 63 + "z"]:
        js(f"file('a.bin',{json.dumps(digest)})")
        expect(
            "摘要长度和字符",
            "!preview() && q('[data-file-sha]').getAttribute('aria-invalid')==='true'",
        )
    js("file('flux-演示.safetensors')")
    if cap:
        js("put('#repo-search','港湾');q('#view-root').scrollTop=0;scrollTo(0,0)")
        cap("手动接收")
        js("q('.repo-command summary').click()")
        for w, h, theme in [
            (1440, 900, "day"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            lib.size(c, w, h, theme)
            js("guide().scrollIntoView({block:'start'})")
            if js("fit().length===0") is not True:
                raise AssertionError((w, js("fit()")))
            cap("安装核对-" + str(w))
        lib.size(c, 1440, 900)
    js("q('[data-setup-action=detail]').click()")
    expect(
        "参数范围",
        "visible(q('#mc-detail')) && q('#mc-detail-body').textContent.includes('默认') && /必填|选填/.test(q('#mc-detail-body').textContent)",
    )
    js(
        "q('[data-close=mc-detail]').click();q('[data-setup-action=back]').click();flip()"
    )
    js("window.fixtureRoute=true;q('[data-refresh-lab]').click()")
    wait(c, "!!q('[data-try=A]:enabled')")
    js("window.pauseRoute=true;q('[data-refresh-lab]').click()")
    wait(c, "!!window.resumeRoute")
    expect("刷新阻止旧路线试用", "!!q('[data-try=A]:disabled')")
    js("window.failRoute=true;resumeRoute()")
    wait(c, "q('[data-lab-msg]').textContent.includes('失败')")
    expect("路由失败阻止试用", "!!q('[data-try=A]:disabled')")
    js("window.failRoute=window.pauseRoute=false;q('[data-refresh-lab]').click()")
    wait(c, "!!q('[data-try=A]:enabled')")
    expect(
        "无副作用",
        "!blocks.length && !window.__errs.length && !calls.some(s=>s.startsWith('/api/models') || s.startsWith('/api/providers') || s.startsWith('/api/jobs'))",
    )


def registration(c, folder=None):
    js = c.eval
    js(
        "window.pausePatch=true;openGuide(localRow());q('[data-setup-action=form]').click()"
    )
    wait(
        c,
        "visible(q('#mc-form')) && q('#mf-be').value==='local' && q('#mf-be').disabled",
    )
    js("put('#mf-note','本地备注');q('#mf-submit').click();q('#mf-submit').click()")
    wait(c, "!!window.resumePatch")
    # 输入必须经浏览器派发，直接写 value 即使控件被锁也能改掉。
    js("q('#mf-note').focus()")
    c.cmd("Input.insertText", text="追加内容")
    assert js(
        "q('#mf-note').value==='本地备注' && document.activeElement!==q('#mf-note')"
    ), "保存中不能继续改动登记"
    assert js("""q('#mf-submit').getAttribute('aria-busy')==='true'
        && q('#mf-submit').textContent.includes('保存中') && q('[data-close=mc-form]').textContent==='关闭'
        && !q('[data-close=mc-form]').closest('[inert],:disabled')"""), (
        "保存中可关闭登记"
    )
    bc.capture(c, folder, "仓库-保存中")
    js(
        "q('[data-close=mc-form]').click();openGuide(remoteRow());q('[data-setup-action=form]').click()"
    )
    assert js("!q('#mf-name').closest('[inert]') && q('#mf-submit').disabled"), (
        "新登记不继承正文锁"
    )
    js("put('#mf-name','远程速写');resumePatch()")
    wait(c, "!q('#mf-submit').disabled")
    # 覆盖原表单 150ms 退场动画结束后，仍须保留快速打开的新登记。
    js("new Promise(r=>setTimeout(r,260))")
    assert (
        js(
            "window.patchCount===1 && visible(q('#mc-form')) && q('#mf-name').value==='远程速写' && q('#mf-be').value==='remote'"
        )
        is True
    ), "过期保存不能关闭新表单"
    js("window.failPatch=true;put('#mf-note','远程备注');q('#mf-submit').click()")
    wait(c, "window.patchCount===2")
    js("resumePatch()")
    wait(c, "q('#mf-error').textContent.includes('模拟登记保存失败')")
    js("q('#mf-note').focus()")
    assert js("""document.activeElement===q('#mf-note') && q('#mf-note').value==='远程备注'
        && q('#mf-name').value==='远程速写' && q('#mf-be').value==='remote'
        && ['cap','be','prov','model','model-free'].every(key=>q('#mf-'+key).disabled)
        && q('[data-close=mc-form]').textContent==='取消' && !q('#mf-submit').disabled
        && !q('#mf-submit').hasAttribute('aria-busy')"""), (
        "保存失败恢复编辑并保留登记主键"
    )
    print("PASS 保存中保护登记、失败恢复输入且保留锁定主键")
    js("window.pausePatch=false;q('#mf-submit').click()")
    wait(
        c,
        "remoteRow()?.textContent.includes('远程速写') && localRow()?.textContent.includes('港湾速写') && !visible(q('#mc-form'))",
    )
    assert (
        js(
            "!blocks.length && !window.__errs.length && calls.filter(s=>s.startsWith('/api/models/')).length===1"
        )
        is True
    )
    print("PASS 防重复提交、过期结果不能关闭新表单、同名远程登记单独修改")


def cross_links(c):
    launch(c, "routes")
    c.eval("openGuide(localRow());q('[data-setup-action=route]').click()")
    wait(
        c,
        "visible(q('tr.slot[data-engine-located][data-cap=image][data-backend=local]'))",
    )
    assert (
        c.eval(
            "!blocks.length && !window.__errs.length && !calls.some(p=>p.startsWith('/api/providers'))"
        )
        is True
    )
    launch(c, "history")
    c.eval("openGuide(remoteRow());q('[data-setup-action=history]').click()")
    wait(
        c,
        """q('#mc-val-provider')?.value==='mflux' && q('#mc-val-model')?.value==='flux1-schnell'
    && q('#mc-val-capability')?.value==='image' && q('#mc-val-backend')?.value==='remote'""",
    )
    assert (
        c.eval(
            "!blocks.length && !window.__errs.length && !calls.some(p=>p.startsWith('/api/providers'))"
        )
        is True
    )
    print("PASS 安装引导定位本地能力轨与自建档验证记录，不改默认或参数")


MUTATIONS = [
    ("repo.js", "terms.every(", "terms.some(", "多词跨字段搜索"),
    ("repo.js", "tr.dataset.state===stateEl.value", "true", "空结果"),
    (
        "repo.js",
        "r.dataset.modelKey===key",
        'r.dataset.key===target.provider+"/"+target.model_code',
        "四维精确定位",
    ),
    ("model-files.js", "!safe || !valid;", "!valid;", "文件名白名单"),
    ("model-files.js", "{64}$", "{63,65}$", "摘要长度和字符"),
    ("model-files.js", "pending?.abort();", "void 0;", "跨档取消目录请求"),
    ("model-files.js", "const display=", "const display=false && ", "屏蔽误填链接"),
    (
        "repo.js",
        "submit.onclick!==save || !modal.isConnected",
        "!modal.isConnected",
        "过期保存不能关闭新表单",
    ),
    ("selection.js", "btn.disabled=true;", "btn.disabled=false;", "刷新阻止旧路线试用"),
    ("repo.js", "setInert(fields, 'model-save', true);", "", "保存中不能继续改动登记"),
    (
        "repo.js",
        "if (submit.onclick === save) {",
        "if (false) {",
        "保存失败恢复编辑并保留登记主键",
    ),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--screenshots", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("验收要求开启断言")
    os.environ.update(FASTVIDEO_AUTO_START_WORKER="0")
    with tempfile.TemporaryDirectory() as temp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "web")
            if args.mutations
            else args.before
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            seed(token)
            check_repo(c, "ok", args.screenshots, bool(args.before))
            if args.mutations:
                for i, (name, old, new, reason) in enumerate(MUTATIONS):
                    path = front / "js" / "views" / "models" / name
                    source = path.read_text()
                    assert source.count(old) == 1, (name, old)
                    try:
                        path.write_text(source.replace(old, new))
                        launch(c, "mut" + str(i))
                        if reason in (
                            "过期保存不能关闭新表单",
                            "保存中不能继续改动登记",
                            "保存失败恢复编辑并保留登记主键",
                        ):
                            registration(c)
                        else:
                            functional(c)
                    except AssertionError as error:
                        if error.args != (reason,):
                            raise
                        print("PASS 定向验红", reason)
                    else:
                        raise AssertionError("未识别故障 " + reason)
                    finally:
                        path.write_text(source)
                launch(c, "restored")
                functional(c)
                print("PASS 恢复后复测")
            if not args.before:
                registration(c, args.screenshots)
                cross_links(c)
            print("PASS 模型仓库")


if __name__ == "__main__":
    main()
