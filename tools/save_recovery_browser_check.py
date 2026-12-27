"""隔离 Chromium 强制刷新、断网、回执丢失、重入和冲突。只写临时库，不启动 Worker。"""

import argparse
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc
from form_experience_browser_check import PROBE as FORMS

MUTATIONS = {
    "brief": (
        "js/views/writing-editor.js",
        "      briefBox.write(editor.briefDraft);",
        "",
        "摘要恢复",
    ),
    "receipt": (
        "js/studio/attempts.js",
        "  const previous = box.read();",
        "  const previous = null;",
        "未知结果同键",
    ),
    "pending": (
        "js/submission.js",
        "    return operation.pending;",
        "    // no coalescing",
        "同一文字任务只发一次",
    ),
}

PROBE = (
    FORMS
    + """
// CDP 壳在浏览器弹出原生对话框时选择继续。另验证 beforeunload 确实阻止了默认操作。
window.guarded = () => !window.dispatchEvent(new Event('beforeunload',{cancelable:true}));
window.start = async () => {
  await setup();
  window.api = (await import('/js/api.js')).api;
  window.store = (await import('/js/store.js')).store;
  window.attempts = [];
  api.submitJob = async body => {
    attempts.push(body);
    await pause(80);
    throw Object.assign(Error('断网'), {outcomeUnknown:true});
  };
};
"""
)


def check(c, token, screens):
    js = c.eval
    failures = set()
    checks = 0

    def expect(value, name):
        nonlocal checks
        checks += 1
        if not value:
            failures.add(name)
            print("未通过", theme, name, flush=True)

    def wait(cond):
        assert bc.wait_for(c, f"Boolean({cond})", timeout=9), (
            cond,
            js(
                "[location.href,window.__errs,document.body.innerText.slice(0,320),q('#jm-error')?.innerText]"
            ),
        )

    def snap(name):
        bc.capture(c, screens, f"{theme}-{name}", delay=160)

    def visit(tab, selector):
        if js("!!window.q"):
            expect(not js("window.__errs"), "切页前无脚本错误")
        old = js("performance.timeOrigin")
        if tab:
            c.cmd("Page.navigate", url=f"{bc.BASE}/?case={theme}-{old}#{tab}")
        else:
            c.cmd("Page.reload", ignoreCache=True)
        wait(f"performance.timeOrigin!=={old} && window.q && q('{selector}')")
        js("start()")

    def open_job():
        js("go('generate')")
        wait("q('#gen-new')")
        js("q('#gen-new').click()")
        wait("visible(q('#jm-prompt')) && q('[data-param=width]')")
        js("pause(200)")

    for theme, width, height in [("day", 1280, 800), ("night", 390, 844)]:
        bc.viewport(c, width, height)
        c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source=f"localStorage.setItem('fv.theme','{theme}')",
        )
        pid = bc.api("/api/projects", token, "POST", {"name": "潮声" + theme})["id"]
        base = f"/api/projects/{pid}"
        eid = bc.api(base + "/episodes", token, "POST", {"title": "归航"})["id"]
        did = bc.api(
            base + "/documents",
            token,
            "POST",
            {
                "title": "雨后的码头",
                "kind": "script",
                "content": "工作区原稿",
                "summary": "初稿",
                "episode_id": eid,
            },
        )["id"]
        doc = f"/api/documents/{did}/content"
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
        visit(f"writing/1/a{did}", "#doc-text")
        js("""setField('#doc-text','离线未完成的正文'); q('#doc-brief-edit').click();
              setField('#doc-brief-summary-input','雨后的约定');setField('#doc-brief-outro-input','汽笛声');
              window.realSave=api.saveDocContent;api.saveDocContent=async()=>{throw Error('模拟断网')};
              q('#doc-save').click();pause(80)""")
        expect(
            js("guarded() && q('#doc-text').value==='离线未完成的正文'"),
            "断网保留与离开保护",
        )
        expect(bc.api(doc, token)["content"] == "工作区原稿\n", "失败不写库")
        visit(None, "#doc-text")
        expect(
            js("q('#doc-text').value==='离线未完成的正文' && guarded()"), "正文刷新恢复"
        )
        expect(
            js(
                "q('#doc-brief-summary-input').value==='雨后的约定' && q('#doc-brief-outro-input').value==='汽笛声'"
            ),
            "摘要恢复",
        )
        snap("doc")
        js("setField('#doc-text','保留这份');void go('projects')")
        wait("q('[data-discard]')")
        js("q('[data-cancel]').click();pause(60)")
        expect(js("q('#doc-text').value==='保留这份' && guarded()"), "取消离开")
        js("void go('projects')")
        wait("q('[data-discard]')")
        snap("leave")
        expect(js("!!q('[data-keep]')"), "暂存并离开")
        js("(q('[data-keep]')||q('[data-discard]')).click()")
        wait("q('#proj-sort')")
        js(f"go('writing',1,{did})")
        wait("q('#doc-text')")
        expect(js("q('#doc-text').value==='保留这份'"), "切页恢复")
        js("setField('#doc-text','主动丢弃');void go('projects')")
        wait("q('[data-discard]')")
        js("q('[data-discard]').click()")
        wait("q('#proj-sort')")
        visit(f"writing/1/a{did}", "#doc-text")
        expect(js("q('#doc-text').value==='工作区原稿\\n' && !guarded()"), "丢弃不复活")
        js("""window.realSave=api.saveDocContent;window.count=0;
        api.saveDocContent=async(...args)=>{count++; await new Promise(r=>window.release=r);return realSave(...args)};
        setField('#doc-text','正在提交的第一稿');q('#doc-save').click();q('#doc-save').click();
        setField('#doc-text','保存途中继续写的第二稿');release();""")
        wait("!q('#doc-save').disabled")
        expect(
            js("count===1 && guarded()")
            and bc.api(doc, token)["content"] == "正在提交的第一稿\n",
            "慢保存不吞新输入",
        )
        visit(None, "#doc-text")
        expect(
            js(
                "q('#doc-text').value==='保存途中继续写的第二稿' && !q('#doc-conflict-refresh')"
            ),
            "保存后草稿绑定新版本",
        )
        js("setField('#doc-text','待核对的第二稿')")
        remote = bc.api(doc, token)
        bc.api(
            doc,
            token,
            "PUT",
            {"content": "另一端修改", "expected_version": remote["version"]},
        )
        visit(None, "#doc-text")
        conflict = js(
            "q('#doc-text').value==='待核对的第二稿' && !!q('#doc-conflict-refresh')"
        )
        expect(conflict, "过期草稿保留原令牌")
        if conflict:
            snap("conflict")
            remote = bc.api(doc, token)
            bc.api(
                doc,
                token,
                "PUT",
                {"content": "再次变更", "expected_version": remote["version"]},
            )
            js("q('#doc-conflict-refresh').click()")
            wait(
                "q('#doc-conflict-refresh') && document.body.innerText.includes('再次变更')"
            )
            expect(
                js("guarded() && q('#doc-text').value==='待核对的第二稿'"),
                "二次冲突仍需核对",
            )
            js("q('#doc-conflict-refresh').click()")
            wait("q('#doc-save') && !q('#doc-conflict-refresh')")
            js("""window.real=api.saveDocContent;
                api.saveDocContent=async(...args)=>{await real(...args);throw Error('回执丢失')};
                q('#doc-save').click()""")
            wait("!q('#doc-save').disabled")
            visit(None, "#doc-text")
            expect(
                js("!guarded() && q('#doc-text').value==='待核对的第二稿\\n'"),
                "已落盘回执丢失不复活",
            )
        visit("projects", "#proj-sort")
        js("q('#btn-new-project').click()")
        wait("visible(q('#np-name'))")
        js("setField('#np-name','暂存项目');setField('#np-desc','只在这个账号可见')")
        visit(None, "#proj-sort")
        js("q('#btn-new-project').click()")
        wait("visible(q('#np-name'))")
        js("q('[data-draft-action=resume]')?.click()")
        expect(
            js(
                "q('#np-name').value==='暂存项目' && q('#np-desc').value==='只在这个账号可见'"
            ),
            "新项目恢复",
        )
        visit("projects", "#proj-sort")
        open_job()
        js("""setField('#jm-mode','local');setField('#jm-prompt','潮水漫过石阶');
            setField('[data-param=width]','768');q('#jm-submit').click();q('#jm-submit').click()""")
        wait("!q('#jm-submit').disabled && attempts.length")
        first = js("attempts[0].idempotency_key")
        expect(
            js("attempts.length===1 && q('#jm-error').innerText.includes('核对')"),
            "生成连点只发一次",
        )
        visit("projects", "#proj-sort")
        open_job()
        expect(
            js("""(()=>{const btn=q('#job-modal [data-draft-action=resume]');
          if(!btn)return false;const r=btn.getBoundingClientRect();
          return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===btn;})()"""),
            "恢复入口在首屏可点",
        )
        snap("job")
        js("q('#job-modal [data-draft-action=resume]')?.click()")
        expect(
            js(
                "q('#jm-prompt').value==='潮水漫过石阶' && q('[data-param=width]').value==='768' && !q('#jm-confirm')?.checked"
            ),
            "作业恢复",
        )
        js("""if(!q('#jm-prompt').value){setField('#jm-mode','local');setField('#jm-prompt','潮水漫过石阶');setField('[data-param=width]','768')}
            q('#jm-submit').click()""")
        wait("!q('#jm-submit').disabled && attempts.length")
        expect(
            js("attempts[0].idempotency_key") == first and bool(first), "未知结果同键"
        )
        js("setField('#jm-prompt','换了一条提示词');q('#jm-submit').click()")
        wait("!q('#jm-submit').disabled && attempts.length===2")
        expect(js("attempts[1].idempotency_key") != first, "更改输入换键")
        expect(
            js("""(async()=>{const {submitTextJob}=await import('/js/submission.js');
            let n=0;const owner={},send=async()=>{n++;await pause(40);return {job_id:9}};
            const start=()=>submitTextJob(owner,send,1,{prompt:'文字'});
            await Promise.all([start(),start()]);return n===1})()"""),
            "同一文字任务只发一次",
        )
        visit("writing/2", "#shot-new")
        js(
            "q('#shot-new').click();setField('#sm-summary','没有存盘的镜头');setField('#sm-duration',3);q('#sm-cancel').click()"
        )
        expect(js("!guarded()"), "关窗释放提醒")
        js(
            "q('#shot-new').click();q('#shot-modal [data-draft-action=resume]')?.click()"
        )
        expect(
            js(
                "q('#sm-summary').value==='没有存盘的镜头' && q('#sm-duration').value==='3'"
            ),
            "镜头误关恢复",
        )
        js(
            "setField('#sm-summary','本集第一镜');q('#sm-save').click();q('#sm-save').click()"
        )
        wait("q('#shot-new') && q('#shot-modal').hidden")
        expect(len(bc.api(f"/api/episodes/{eid}/shots", token)) == 1, "连点只新增一镜")
        visit("audio/0", "#audio-text")
        js("setField('#audio-speaker','船长');setField('#audio-text','快上船。')")
        visit(None, "#audio-text")
        expect(
            js(
                "q('#audio-speaker').value==='船长' && q('#audio-text').value==='快上船。'"
            ),
            "台词刷新恢复",
        )
        visit("projects", "#proj-sort")
        js("go('assets',1)")
        wait("q('#as-draft-name') && q('#as-f-biography')")
        js("setField('#as-draft-name','归航者');setField('#as-f-biography','来自北方')")
        visit(None, "#as-f-biography")
        expect(
            js("q('#as-f-biography').value==='来自北方' && guarded()"),
            "资产创作刷新恢复",
        )
        js("""window.creates=0;window.updates=0;const create=api.createAsset,update=api.updateAsset;
            api.createAsset=async(...p)=>{creates++;return create(...p)};
            api.updateAsset=async(...p)=>{updates++;await new Promise(r=>window.resumeSave=r);return update(...p)};
            setField('#as-draft-name','归航者');setField('#as-f-biography','来自北方');
            q('[data-save-text]').click();q('[data-save-text]').click()""")
        wait("window.resumeSave")
        js("setField('#as-f-biography','远航十年');resumeSave()")
        wait("q('#as-target')?.value>0 && q('#as-f-biography')")
        asset = int(js("q('#as-target').value"))
        expect(
            js(
                "creates===1 && updates===1 && q('#as-f-biography').value==='远航十年' && guarded()"
            ),
            "资产连点和迟到回执",
        )
        expect(
            bc.api(f"/api/assets/{asset}/character-profile", token)["biography"]
            == "来自北方",
            "人物档案使用点击时快照",
        )
        snap("asset")
        visit(f"assets/0/a{asset}", "#ad-summary")
        js("setField('#ad-summary','库中资产暂存简介')")
        visit(None, "#ad-summary")
        expect(
            js("q('#ad-summary').value==='库中资产暂存简介' && guarded()"),
            "资产详情刷新恢复",
        )
        visit("projects", "#proj-sort")
        js("store.pilots.desktop_preparation=true;go('composition')")
        wait("q('[data-film] [data-panel=titles]')")
        js("q('[data-panel=titles]').click();pause(200)")
        wait("q('[data-inspector] [data-add]')")
        js(
            "q('[data-inspector] [data-add]').click();setField('[data-inspector] [name=text]','日落时归航')"
        )
        expect(js("guarded()"), "字幕离开提醒")
        visit("projects", "#proj-sort")
        js("store.pilots.desktop_preparation=true;go('composition')")
        wait("q('[data-film] [data-panel=titles]')")
        js("q('[data-panel=titles]').click();pause(200)")
        wait("q('[data-inspector] [data-add]')")
        js("q('[data-inspector] [data-draft-action=resume]')?.click()")
        expect(
            js("q('[data-inspector] [name=text]')?.value==='日落时归航' && guarded()"),
            "字幕草稿恢复",
        )
        snap("titles")
        visit("projects", "#proj-sort")
        expect(
            js("""(async()=>{
          const {tabDraft}=await import('/js/studio/drafts.js');
          const {clearTemporary,hasTemporaryDrafts}=await import('/js/studio/memory.js');
          const uid=store.user.id,box=tabDraft('test',1);box.write('稿件');
          const separate=tabDraft('test',2).read()===null;
          store.user.id=uid+101;
          const other=tabDraft('test',1);
          const isolated=other.read()===null && box.read()===null && !box.write('越界');
          other.write('另一份');store.user.id=uid;
          const kept=box.read()==='稿件' && hasTemporaryDrafts(uid);
          clearTemporary(uid);
          const cleared=box.read()===null && !hasTemporaryDrafts(uid);
          store.user.id=uid+101;const untouched=other.read()==='另一份';
          clearTemporary(uid+101);store.user.id=uid;
          return separate && isolated && kept && cleared && untouched;
        })()"""),
            "账号隔离与退出清理",
        )
        expect(
            js("""(async()=>{
          const {tabDraft}=await import('/js/studio/drafts.js');
          const box=tabDraft('quota',1), orig=Storage.prototype.setItem;
          let alerts=0;const listener=e=>{if(e.detail.text.includes('暂存不可用')) alerts++};
          window.addEventListener('app:toast',listener);
          try {
            Storage.prototype.setItem=()=>{throw new DOMException('满','QuotaExceededError')};
            const failed=!box.write('快照');box.write('新内容');
            return failed && box.read()==='新内容' && alerts===1;
          } finally {
            Storage.prototype.setItem=orig;
            window.removeEventListener('app:toast',listener);box.write(null);
          }
        })()"""),
            "存储不足只提醒一次且内存可读",
        )
        js("go('pipeline',2)")
        wait("visible(q('[data-new-season]'))")
        js("""q('[data-new-season]').click();setField('#season-name','海岸拾遗');
          window.plans=[];api.createSeason=async (id,body)=>{plans.push(body);await pause(100);throw Error('断网')};
          const submit=q('[data-season-ok]');submit.click();submit.click();
          q('[data-season-cancel-modal]').click();""")
        wait("plans.length>0 && !q('[data-season-ok]').disabled")
        expect(
            js(
                "plans.length===1 && visible(q('#season-name')) && q('#season-name').value==='海岸拾遗'"
            ),
            "整季连点与误关",
        )
        original = js("plans[0].idempotency_key")
        visit(None, "[data-new-season]")
        js("""q('[data-new-season]').click();q('#season-modal [data-draft-action=resume]')?.click();
              window.plans=[];api.createSeason=async (id,body)=>{plans.push(body);throw Error('断网')};
              q('[data-season-ok]').click()""")
        wait("plans.length && !q('[data-season-ok]').disabled")
        expect(
            js("plans[0].name==='海岸拾遗' && plans[0].idempotency_key") == original
            and bool(original),
            "整季恢复同键",
        )
        js("setField('#season-name','不同批次');q('[data-season-ok]').click()")
        wait("plans.length===2 && !q('[data-season-ok]').disabled")
        expect(js("plans[1].idempotency_key") != original, "整季改参数换键")
        js("q('[data-season-cancel-modal]').click();go('system-config')")
        wait("visible(q('#nu-pass'))")
        js(
            "window.sentinel=crypto.randomUUID();setField('#nu-pass',sentinel);void go('projects')"
        )
        wait("visible(q('[data-d-cancel]'))")
        js("q('[data-d-cancel]').click();pause(100)")
        expect(
            js("""guarded() && q('#nu-pass').value===sentinel &&
            ![sessionStorage,localStorage].some(s=>Object.values(s).some(x=>x.includes(sentinel)))"""),
            "口令不暂存取消离开可继续",
        )
        js("void go('projects')")
        wait("visible(q('[data-d-ok]'))")
        js("q('[data-d-ok]').click()")
        wait("q('#proj-sort')")
        expect(js("!guarded()"), "确认离开解除提醒")
        js("q('#btn-new-project').click()")
        wait("visible(q('#np-name'))")
        js(
            "setField('#np-name','待删除草稿');q('#np-cancel').click();q('#btn-new-project').click()"
        )
        wait("q('[data-draft-action=drop]')")
        js("q('[data-draft-action=drop]').click()")
        wait("visible(q('[data-d-cancel]'))")
        js("q('[data-d-cancel]').click();pause(80)")
        expect(js("!!q('[data-draft-action=resume]')"), "取消删除草稿")
        js("q('[data-draft-action=drop]').click()")
        wait("visible(q('[data-d-ok]'))")
        js("q('[data-d-ok]').click()")
        wait("!q('[data-draft-action=drop]')")
        js("q('#np-cancel').click();q('#btn-new-project').click()")
        expect(
            js("!q('[data-draft-action=resume]') && !q('#np-name').value"),
            "确认删除不复活",
        )
        visit("assets/0/anew", "#ad-name")
        js("""(async()=>{
            const {pendingImages}=await import('/js/views/asset-detail-references.js');
            window.created=0;window.uploads=0;const create=api.createAsset;
            api.createAsset=async(...args)=>{created++;return create(...args)};
            api.uploadAssetImage=async()=>{uploads++;throw Error('模拟上传失败')};
            pendingImages.push({file:new File(['test'],'test.png')});
            setField('#ad-name','待补参考图');q('#ad-save').click();q('#ad-save').click()
        })()""")
        wait(
            "uploads && !location.hash.endsWith('/anew') && q('#ad-name')?.value==='待补参考图'"
        )
        expect(
            js("created===1 && uploads===1 && !guarded()"), "资产已建上传失败不重复创建"
        )
        expect(not js("window.__errs"), "无脚本错误")
        print(theme, "累计断言", checks, sorted(failures), flush=True)
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutation", choices=MUTATIONS)
    group.add_argument("--frontend", type=Path)
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    ctx = bc.mutated_frontend(*change[:3]) if change else nullcontext(args.frontend)
    with (
        ctx as frontend,
        bc.isolated_browser(PROBE, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        result = check(c, token, args.screens)
    expected = {change[3]} if change else set()
    # 两个入口共用未确认结果的键存储。回退它必须同时破坏两处，且不能牵连其他行为。
    if args.mutation == "receipt":
        expected.add("整季恢复同键")
    assert result == expected, (result, expected)
    print("已拦截 " + "、".join(sorted(result)) if change else "保存和恢复通过")
