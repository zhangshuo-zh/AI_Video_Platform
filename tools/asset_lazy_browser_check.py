"""一次性空库和真实 Chrome。检查资产库资源请求、按需加载、离页取消和草稿。"""

from __future__ import annotations

import argparse
import json

import production_browser_check as bc

RECORDER = r"""
window.q = s => document.querySelector(s);
window.qa = s => [...document.querySelectorAll(s)];
window.resources = () => performance.getEntriesByType('resource')
  .map(r=>new URL(r.name)).filter(u=>u.origin===location.origin)
  .map(u=>u.pathname+u.search);
window.scripts = () => resources().filter(s=>s.startsWith('/js/views/asset'));
window.calls = [];
window.notices = [];
addEventListener('app:toast', e=>notices.push(e.detail.text));
const original = window.fetch;
window.fetch = async (url, opts) => {
  const path = new URL(url, location.href).pathname;
  if (path.startsWith('/api/')) calls.push(path);
  if (path === window.pauseAt) {
    window.pauseAt = null;
    window.pausedSignal = opts.signal;
    await new Promise(resolve => { window.release = resolve; });
  }
  if (path === window.failAt) {
    window.failAt = null;
    return Response.json({detail:'临时读取失败'}, {status:503});
  }
  return original(url, opts);
};
"""

HEAVY = ("asset-detail", "asset-batch-draw", "asset-character-qa", "asset-preparation",
         "asset-studio", "asset-triage", "asset-reference-slots")
MODELS = "/api/providers/available"


def wait(c, expr):
    result = bc.wait_for(c, f"Boolean({expr})", timeout=7)
    assert result is True, (expr, c.eval(
        "[location.hash,window.__errs,window.calls,window.notices,document.body.innerText.slice(-540)]"))


def click(c, selector):
    c.eval(f"q({json.dumps(selector)}).click()")


def check(frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        pid = bc.api("/api/projects", token, "POST", {"name": "资产懒加载验收"})["id"]
        aid = bc.api(f"/api/projects/{pid}/assets", token, "POST",
                     {"kind": "character", "name": "枫叶"})["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid})
        card = f'[data-open="{aid}"]'
        asset = f"/api/assets/{aid}"
        detail_hash = f"#assets/0/a{aid}"
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        bc.mc.go(c, bc.mc.BASE + "/#assets/0")
        wait(c, f"q('{card}')")
        cold = c.eval("scripts()")
        print("  资产库冷启动资源", cold, c.eval("resources().filter(r=>r.startsWith('/api/'))"), flush=True)
        assert "/js/views/assets.js" in cold and not any(
            name in url for url in cold for name in HEAVY), ('资产库提前下载', cold)
        assert not any(path in (asset, MODELS) or path.endswith("/character-qa")
                       for path in c.eval("calls")), c.eval("calls")
        print("  OK  资产列表未下载详情、批量、质检、准备、创作与提取代码，也未发起其专用请求")

        c.cmd("Network.setBlockedURLs", urls=["*/js/views/asset-detail.js*"])
        click(c, card)
        wait(c, "q('[data-asset-module-retry]')")
        assert asset not in c.eval("calls")
        c.cmd("Network.setBlockedURLs", urls=[])
        click(c, "[data-asset-module-retry]")
        wait(c, "q('#ad-name')?.value === '枫叶'")
        assert c.eval("location.hash") == detail_hash
        detail = [s for s in c.eval("scripts()") if s not in cold]
        print("  打开详情新增资源", detail)
        assert any("asset-detail.js?retry=" in url for url in detail), detail
        assert c.eval("calls").count(asset) == 1 and not any("asset-batch-draw" in url for url in detail)
        print("  OK  阻断详情导入后原页可重试，保留目标，详情接口只读一次")

        c.eval("""q('#ad-name').value='枫叶未保存';
            q('#ad-name').dispatchEvent(new Event('input',{bubbles:true}));""")
        click(c, "[data-back]")
        wait(c, "q('.modal:not([hidden]) [data-d-cancel]')")
        click(c, ".modal:not([hidden]) [data-d-cancel]")
        wait(c, "!q('.modal:not([hidden]) [data-d-cancel]')")
        assert c.eval("q('#ad-name').value") == "枫叶未保存" and c.eval("location.hash") == detail_hash
        click(c, "[data-back]")
        wait(c, "q('.modal:not([hidden]) [data-d-ok]')")
        click(c, ".modal:not([hidden]) [data-d-ok]")
        wait(c, "q('#btn-batch-draw')")
        print("  OK  返回前确认，取消保留地址与草稿，明确放弃才离开")

        c.eval(f"window.failAt='{asset}'")
        click(c, card)
        wait(c, "q('[data-ad-retry]')")
        click(c, "[data-ad-retry]")
        wait(c, "q('#ad-name')?.value === '枫叶'")
        assert c.eval("scripts().filter(s=>s.includes('asset-detail.js'))") == [
            s for s in detail if "asset-detail.js" in s]
        click(c, "[data-back]")
        wait(c, "q('#btn-batch-draw')")
        print("  OK  再次打开复用代码，详情数据失败可重新读取")

        c.cmd("Network.setBlockedURLs", urls=["*/js/views/asset-batch-draw.js*"])
        click(c, "#btn-batch-draw")
        wait(c, """notices.some(x=>x.includes('工具加载失败')) && !q('#btn-batch-draw').disabled""")
        c.cmd("Network.setBlockedURLs", urls=[])
        before = c.eval("calls").count(MODELS)
        c.eval(f"window.pauseAt='{MODELS}';q('#btn-batch-draw').click();"
               "q('#btn-batch-draw').dispatchEvent(new Event('click'))")
        wait(c, "window.release")
        assert c.eval("calls").count(MODELS) == before + 1, "双击重复请求"
        assert c.eval("q('#btn-batch-draw').getAttribute('aria-busy')") == "true"
        click(c, card)
        wait(c, "q('#ad-name')")
        assert c.eval("window.pausedSignal?.aborted"), "离页未取消"
        c.eval("release()")
        wait(c, "!q('.bd-dialog')")
        click(c, "[data-back]")
        wait(c, "q('#btn-batch-draw')")
        assert not c.eval("!!q('.bd-dialog')")
        print("  OK  批量抽卡导入可重试，双击只发一组请求，离开后取消读取、不迟到弹窗")

        c.eval("q('#btn-batch-draw').click();q('#btn-batch-draw').click()")
        wait(c, "q('.bd-dialog[open] #bd-cancel')")
        assert c.eval("qa('.bd-dialog').length") == 1
        click(c, "#bd-cancel")
        wait(c, "!q('.bd-dialog')")
        late = [s for s in c.eval("scripts()") if s not in cold and s not in detail]
        print("  打开批量抽卡新增资源", late)
        assert any("asset-batch-draw.js?retry=" in url for url in late), late
        assert not any("asset-character-qa" in url for url in late)
        print("  OK  重开批量抽卡只有一个弹窗，未提交任何作业")

        qa_path = f"/api/projects/{pid}/assets/character-qa"
        c.eval(f"window.failAt='{qa_path}';q('#btn-character-qa').click();q('#btn-character-qa').click()")
        wait(c, "q('#qa-summary')?.textContent.includes('质检扫描失败')")
        assert c.eval("qa('#qa-summary').length") == 1
        click(c, "#qa-refresh")
        wait(c, "q('#qa-summary')?.textContent.includes('已扫描')")
        assert c.eval("calls").count(qa_path) == 2
        click(c, "#qa-close")
        wait(c, "!q('#qa-summary')")
        print("  OK  质检单独载入，首次失败后弹窗内可重新扫描")

        c.eval(f"window.failAt='{MODELS}'")
        click(c, "#btn-new-asset")
        wait(c, "q('#ad-name') && q('[data-ad-retry]')")
        c.eval("""q('#ad-name').value='尚未创建的草稿';
                  q('#ad-name').dispatchEvent(new Event('input',{bubbles:true}));""")
        click(c, "[data-ad-retry]")
        wait(c, "!q('[data-ad-retry]') && q('#ad-ai-model')")
        assert c.eval("q('#ad-name').value") == "尚未创建的草稿"
        click(c, "[data-back]")
        wait(c, "q('.modal:not([hidden]) [data-d-ok]')")
        click(c, ".modal:not([hidden]) [data-d-ok]")
        wait(c, "q('#btn-batch-draw')")
        print("  OK  新建时模型列表失败仍可填表，重新加载后保留未保存字段")

        click(c, "#btn-new-asset")
        wait(c, "q('#ad-name') && !q('#ad-name').value")
        click(c, '[data-ad-tab="refs"]')
        c.eval("""(async () => {
          const canvas=document.createElement('canvas');
          canvas.width=canvas.height=1024;
          const png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
          const data=new DataTransfer();
          data.items.add(new File([png], '预选.png', {type:'image/png'}));
          const input=q('[data-slot-upload]');
          input.files=data.files;
          input.dispatchEvent(new Event('change',{bubbles:true}));
        })()""")
        wait(c, """q('.ad-crop-dialog [data-act="raw"]')""")
        click(c, '.ad-crop-dialog [data-act="raw"]')
        wait(c, "q('[data-rm-pending]')")
        c.eval("window.firstPreview=q('[data-rm-pending]');window.dispatchEvent(new CustomEvent('app:refresh'))")
        wait(c, "!firstPreview.isConnected && q('[data-rm-pending]')")
        click(c, "[data-back]")
        wait(c, "q('.modal:not([hidden]) [data-d-cancel]')")
        click(c, ".modal:not([hidden]) [data-d-cancel]")
        wait(c, "!q('.modal:not([hidden]) [data-d-cancel]')")
        assert c.eval("!!q('[data-rm-pending]')")
        click(c, "[data-back]")
        wait(c, "q('.modal:not([hidden]) [data-d-ok]')")
        click(c, ".modal:not([hidden]) [data-d-ok]")
        wait(c, "q('#btn-batch-draw')")
        click(c, "#btn-new-asset")
        wait(c, "q('#ad-name')")
        assert not c.eval("!!q('[data-rm-pending]')")
        click(c, "[data-back]")
        wait(c, "q('#btn-batch-draw')")
        print("  OK  只预选图片同样保护，页内刷新与取消离页保留，明确放弃后不串到下一份草稿")

        # 模拟所有生成和写入，防止回归时触达模型或作业队列。
        c.eval("""(async () => {
          const {api}=await import('/js/api.js');
          const original={...api};
          window.restoreBatch=()=>Object.assign(api,original);
          window.batchTrace={draw:0, enqueue:0};
          api.providerOptions=async()=>[
            {capability:'text',backend:'cloud',provider:'chatgpt',model:'fake',health_state:'ok'},
            {capability:'image',backend:'local',provider:'mock',model:'fake',health_state:'ok'}
          ];
          api.assetRandomCharacter=async()=>{batchTrace.draw++;return {name:'临时角色',summary:'隔离测试'}};
          api.createAsset=()=>new Promise(resolve=>{window.finishCreate=resolve});
          api.enqueueAssetGeneration=async()=>{batchTrace.enqueue++};
        })()""")
        click(c, "#btn-batch-draw")
        wait(c, "q('.bd-dialog[open] #bd-cancel')")
        c.eval("""q('#bd-cnt-char').value='1';q('#bd-cnt-scene').value=q('#bd-cnt-prop').value='0';
                  q('#bd-start').click();""")
        wait(c, "q('#bd-cloud-confirm')?.style.display==='flex'")
        click(c, "#bd-cloud-yes")
        wait(c, "window.finishCreate")
        click(c, "#bd-cloud-yes")
        assert c.eval("batchTrace.draw") == 1, "重复确认导致重复抽卡"
        click(c, "#bd-close-x")
        c.eval("finishCreate({id:987,name:'临时角色'})")
        wait(c, "!q('.bd-dialog')")
        assert c.eval("batchTrace.enqueue") == 0, "关闭后仍提交生成任务"
        c.eval("restoreBatch()")
        print("  OK  重复确认只抽一次，关闭面板后建档结果迟到也不会继续提交生图")

        # 覆盖界面权限分支，服务端鉴权仍使用隔离测试管理员。
        c.eval("""(async () => {
          const {store}=await import('/js/store.js');
          store.permissions=store.permissions.filter(p=>!['asset:write','job:submit','job:read'].includes(p));
          window.dispatchEvent(new CustomEvent('app:refresh'));
        })()""")
        wait(c, f"q('{card}') && !q('#btn-batch-draw')")
        assert not c.eval("!!q('#btn-new-asset,#asset-batch-toggle')")
        assert not c.eval("!!q('[data-asset-source]')"), "无作业读取权限仍可查看来源"
        before = len(c.eval("calls"))
        click(c, card)
        wait(c, "q('#ad-name')?.disabled")
        assert not c.eval("!!q('#ad-save,#ad-gen-studio-card')")
        assert not any(path == MODELS or path.endswith(("asset-generations", "generation-steps"))
                       for path in c.eval("calls")[before:]), c.eval("calls")[before:]
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("  OK  只读权限下无创建、批量写入与生图入口，详情不请求模型和作业")

        bc.mc.go(c, bc.mc.BASE + "/" + detail_hash)
        wait(c, "q('#ad-name')?.value === '枫叶'")
        deep = c.eval("scripts()")
        assert "/js/views/asset-detail.js" in deep and not any("asset-batch-draw" in s for s in deep)
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("  OK  地址直达既有资产，未下载批量模块，控制台无未捕获异常")


# 仅在临时副本还原缺陷，复用同一套浏览器断言。命中缺陷时命令应非零退出。
MUTATIONS = {
    "eager": ("views/assets.js", "const detail = lazyModule",
              "import './asset-detail.js';\nconst detail = lazyModule"),
    "duplicate": ("views/assets.js", "if (opening || dialog?.isConnected", "if (dialog?.isConnected"),
    "abort": ("views/asset-batch-draw.js", "includeUnregistered: true, signal", "includeUnregistered: true"),
    "post-create": ("views/asset-batch-draw.js",
                    "if (abortCtl.signal.aborted || !dialog.open || stale())", "if (false)"),
    "retry": ("lazy-module.js", "pending = undefined;", "// 保留失败的 Promise"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutate", choices=MUTATIONS)
    mode = parser.parse_args().mutate
    if not mode:
        check()
        return
    path, old, new = MUTATIONS[mode]
    with bc.mutated_frontend("js/" + path, old, new) as frontend:
        check(frontend)


if __name__ == "__main__":
    main()
