"""空库真实合成和 HTTP 模型替身。对照、续查和返工入口在实际 Chrome 上验收。"""
import argparse
import json
import threading
import time
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import production_browser_check as bc


@contextmanager
def local_server():
    calls = []
    model = "qwen3-vl:test"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, data):
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/api/tags"
            self.respond({"models": [{"name": model, "digest": "a" * 64, "size": 100}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                return self.respond({"capabilities": ["vision"]})
            assert self.path == "/api/chat" and body["model"] == model
            message = body["messages"][0]
            assert len(message["images"]) == (3 if len(calls) >= 4 else 6 if len(calls) == 3 else 4)
            calls.append(body["format"]["required"])
            result = {key: {"state": "risk" if key == "prop" else "unclear", "frame": 3,
                            "evidence": "对比图2，图3 <i>红伞</i> 变蓝" if key == "prop" else "图1到图4看不清"}
                      for key in calls[-1]}
            if len(calls) == 1:
                result["outfit"].update(state="risk", evidence="图2黄衣，图3变黑")
            if len(calls) == 4:
                assert message["content"].index('参A') < message["content"].index('参B')
                result["prop"].update(ref_B="红色伞面", evidence="图2红伞，图3变蓝")
                result["face"] = {"state": "clear", "frame": 3, "ref_A": "黑色齐耳短发", "evidence": "图2和图3发型一致"}
                result["outfit"]["ref_A"] = "黄色外套"
            if len(calls) == 5:
                assert calls[-1] == ["prop"]
                result = {"prop": dict(left="红色伞面", right="蓝色伞面", reference="红伞",
                                       reason="与设定颜色不符", at="right", state="risk")}
            if len(calls) == 6:
                assert calls[-1] == ["face", "outfit"]
                result = {k: dict(left="短发穿黄衣", right="帽檐下黄衣", reference="短发黄衣",
                                  reason="帽型不同" if k=="face" else "衣服相同", at="right",
                                  state="risk" if k=="face" else "clear") for k in calls[-1]}
            if len(calls) in (7, 8):
                assert calls[-1] == ["prop"]
                result = {"prop": dict(left="红色伞面", right="蓝色伞面", reference="红伞",
                                       reason="颜色明显不同", at="right",
                                       state="clear" if len(calls) == 7 else "risk")}
            if len(calls) == 2:
                result = {}  # 模拟批量中途残缺回执。
            time.sleep(.35)
            self.respond({"done": True, "model": model, "message": {"content": json.dumps(result)}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def check(c, token, port, calls, out, close_pending=False):
    import worker
    from repositories.engine_instances import engine_instances
    from tests.test_m3_features import _make_approved_video

    def wait(expr):
        if not bc.wait_for(c, expr, 10):
            bc.capture(c, out, "failed")
            raise AssertionError((expr, c.eval("""[window.__errs,location.hash,q('.dq-dialog')?.innerText,
                                  document.body.innerText.slice(-140)]""")))

    def click(sel):
        wait(f"visible(q('{sel}'))")
        c.eval(f"q('{sel}').click()")

    def create(path, **body):
        return bc.api(path, token, "POST", body)["id"]

    pid = create("/api/projects", name="雨幕抽检")
    uri = f"/api/projects/{pid}"
    eid = create(uri+"/episodes", title="离别")
    actor = create(uri+"/assets", kind="character", name="林雾")
    item = create(uri+"/assets", kind="prop", name="红伞")
    from io import BytesIO
    from PIL import Image
    from services.asset_media import upload_asset_image
    from config import FILES_DIR

    for aid, shade in ((actor, "yellow"), (item, "red"), (actor, "green")):
        buffer = BytesIO()
        Image.new("RGB", (150, 110), shade).save(buffer, format="PNG")
        buffer.seek(0)
        asset = upload_asset_image(aid, buffer, "image/png")
        if aid == item:
            prop_file = FILES_DIR / asset.ref_images[-1]
    for n, color in enumerate(("red", "green", "blue")):
        sid = create(f"/api/episodes/{eid}/shots", summary=color, prompt=color, duration=2,
                     asset_ids=[actor] if n == 1 else [actor, item])
        _make_approved_video(pid, eid, sid, bc.mc._admin_id(), color, seconds=2)
    cid = create(uri+"/compositions", episode_id=eid, width=640, height=360, fps=24)
    jid = worker.run_once("visual")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    bc.viewport(c, 1440, 930)
    bc.mc.go(c, bc.BASE + "/#composition")
    click("[data-quality-cut]")
    click("[data-dq-run]")
    wait("visible(q('[data-vq-open]'))")
    assert c.eval("""import('/js/visual-quality.js').then(({visualSummary})=>{
        const report={metrics:{decoded:true},truncated:true,visual:{groups:[],total:8,risks:1,unclear:0}};
        const hidden=!visualSummary(report).includes("data-vq-open");
        report.visual.regions=[{}];
        return hidden && visualSummary(report).includes("data-vq-open");
    })"""), "仅局部的截断报告仍可重查"
    assert not calls
    engine_instances.create({"engine_code": "ollama", "endpoint": f"http://127.0.0.1:{port}", "display_name": "受控模型"})
    click("[data-vq-open]")
    wait("qa('.vq-strip img').length===4 && visible(q('[data-vq-run]'))")
    assert c.eval("q('[data-vq-select]').value") == "1-3", "隔镜道具优先"
    assert c.eval("q('[data-vq-scope]').innerText.includes('道具') && !q('[data-vq-scope]').innerText.includes('动作')")
    assert not calls
    bc.capture(c, out, "plan")
    click("[data-vq-batch]")
    wait("q('.vq-message')?.innerText.includes('已停止')")
    assert len(calls) == 2 and calls[0] == ["face", "outfit", "prop"]
    assert c.eval("q('[data-vq-count]').innerText.includes('已抽检 1 / 6')"), "失败组不算完成"
    click("[data-vq-back]")
    wait("visible(q('[data-dq-code=visual_prop] [data-vq-open]'))")
    assert c.eval("!q('[data-dq-code=visual_prop] i')")
    click("[data-dq-code=visual_prop] [data-vq-open]")
    wait("visible(q('[data-vq-item=prop]')) && qa('.vq-strip img').length===4")
    assert c.eval("q('[data-vq-item=prop]').innerText.includes('图3 <i>红伞</i> 变蓝') && !q('.vq-panel i')")
    assert c.eval("q('[data-vq-item=face]').innerText.includes('证据不足') && !q('[data-vq-item=face] [data-dq-mark]')")
    assert c.eval("q('[data-vq-batch]').innerText.includes('5 组')")
    bc.viewport(c, 390, 844)
    wait("q('.modal-body .vq-panel').scrollWidth<=q('.modal-body .vq-panel').clientWidth+1")
    bc.capture(c, out, "mobile")
    bc.viewport(c, 1440, 930)
    click("[data-vq-batch]")
    click("[data-vq-stop]")
    wait("visible(q('[data-vq-run]')) && q('[data-vq-count]').innerText.includes('已抽检 2 / 6')")
    assert len(calls) == 3 and calls[1] == calls[2]
    click('[data-vq-step="-1"]')
    wait("visible(q('[data-vq-item=prop] [data-vq-seek]'))")
    wait("qa('[data-vr-key]').length===3 && qa('.vr-card img').every(i=>i.naturalWidth>0)")
    assert c.eval("qa('.vr-card')[0].innerText.includes('林雾') && qa('.vr-card')[1].innerText.includes('红伞')")
    c.eval("qa('[data-vr-key]')[0].click(); qa('[data-vr-key]')[1].click()")
    assert c.eval("qa('[data-vr-key]')[2].disabled && !visible(q('[data-vq-batch]'))"), "选图仅用于本组"
    assert c.eval("q('[data-vq-run]').innerText.includes('2 张')")
    click("[data-vq-run]")
    wait("visible(q('[data-vq-run]')) && !!q('.vr-compare')")
    assert c.eval("q('.vq-result .vr-receipt').innerText.includes('参B 红伞') && q('.vr-compare').innerText.includes('仅四帧')"), "显示带图与无图对照"
    assert c.eval("q('.vr-compare summary').innerText.includes('角色外观、服装结论不同，请核对')")
    assert c.eval("q('[data-vr-caution]').innerText.includes('服装原有疑点尚未排除')")
    assert c.eval("q('[data-vq-select]').selectedOptions[0].textContent.includes('原疑点待核')")
    click(".vr-compare summary")
    assert c.eval("q('.vr-compare').innerText.includes('证据不足 → 本次未见疑点')")
    bc.viewport(c, 390, 844)
    wait("q('.vq-panel').scrollWidth<=q('.vq-panel').clientWidth+1")
    click("[data-vr-zoom]")
    wait("q('.vr-large img').clientWidth>150 && q('.vq-panel').scrollWidth<=q('.vq-panel').clientWidth+1")
    assert c.eval("qa('[data-vr-key]:checked').length===2 && q('.vr-compare').open")
    click("[data-vr-zoom]")
    assert c.eval("!q('.vr-large') && q('[data-vr-zoom]').getAttribute('aria-pressed')==='false'")
    bc.capture(c, out, "with-reference")
    bc.viewport(c, 1440, 930)
    assert len(calls) == 4
    report = bc.api(f"/api/compositions/{cid}/quality", token)["report"]
    group = report["visual"]["groups"][0]
    assert [r["name"] for r in group["references"]] == ["林雾", "红伞"]
    assert group["comparison"]["references"] == [] and group["items"]["face"]["state"] == "clear"
    assert group["items"]["prop"]["evidence"].startswith("参B「红色伞面」")
    risk, = [f for f in report["findings"] if f["section"] == "visual"]
    assert risk["shots"] == [1, 3] and risk["start_ms"] == report["visual"]["groups"][0]["times_ms"][2]
    from journey_regions import drag_box
    c.eval(f"q('[data-vi-mode]').value='{item}';q('[data-vi-mode]').dispatchEvent(new Event('change'))")
    wait("qa('.vi-stage img').every(i=>i.naturalWidth>0) && !q('[data-vq-run]').disabled")
    assert c.eval("qa('.vr-card:not([hidden])').length===1 && q('[data-vr-key]:checked').closest('label').innerText.includes('红伞')")
    c.eval("q('[data-vr-key]:checked').click()")
    assert c.eval("!visible(q('[data-vq-batch]'))"), "局部禁用批量"
    assert c.eval("!visible(q('[data-vf-start]'))"), "无参考图禁用按需检查"
    c.eval("q('.vr-card:not([hidden]) input').click()")
    assert c.eval("q('[data-vi-guide]').innerText.includes('轮廓')")
    assert c.eval("q('[data-vr-note]').innerText.includes('隐藏道具名')")
    drag_box(c, 0, [100, 200, 600, 800])
    click('[data-vi-copy]')
    assert c.eval("qa('.vi-pane canvas').every(i=>Math.abs(i.width-320)<6 && Math.abs(i.height-216)<6)")
    c.eval("qa('[data-vi-frame]')[1].value='4';qa('[data-vi-frame]')[1].dispatchEvent(new Event('change'))")
    wait("!q('[data-vq-run]').disabled")
    click("[data-vq-run]")
    wait("visible(q('[data-vq-run]')) && !!q('.vi-history')")
    assert c.eval("q('.vi-history').innerText.includes('图4「蓝色伞面」') && !q('.vi-history [data-dq-mark]')")
    assert c.eval("q('.vq-result [data-vq-item=prop]').innerText.includes('图3变蓝')"), "局部不覆盖四帧"
    updated = bc.api(f"/api/compositions/{cid}/quality", token)["report"]["visual"]
    assert updated["groups"] == report["visual"]["groups"] and updated["risks"] == report["visual"]["risks"]
    saved, = updated["regions"]
    assert saved["region"]["left"]["box"] == saved["region"]["right"]["box"] and saved["items"]["prop"]["frame"] == 4
    assert c.eval("""import('/js/visual-regions.js').then(({sameRegion})=>{
        const left={frame:1,box:[0,10,300,900]},right={frame:4,box:[0,0,1000,1000]};
        const sent={asset_id:3,left,right};
        return sameRegion({right,asset_id:3,left:{box:left.box,frame:1}},sent)
          && !sameRegion({...sent,left:right},sent)
          && !sameRegion({...sent,right:{...right,box:left.box}},sent)
          && !sameRegion({...sent,asset_id:2},sent);
    })"""), "逐项核对回执"
    c.eval("""q('.vi-stage').focus()""")
    for direction, modifiers in (("ArrowRight", 0), ("ArrowLeft", 8)):
        for phase in ("keyDown", "keyUp"):
            c.cmd("Input.dispatchKeyEvent", type=phase, key=direction, code=direction, modifiers=modifiers)
    assert c.eval("Math.abs(q('.vi-pane canvas').width-314)<4"), "键盘调整选框"
    click('[data-vi-full]')
    click('[data-vi-reuse]')
    wait("Math.abs(q('.vi-pane canvas').width-320)<6")
    bc.viewport(c, 390, 844)
    wait("q('.vq-panel').scrollWidth<=q('.vq-panel').clientWidth+1")
    bc.capture(c, out, "region-mobile")
    c.eval(f"q('[data-vi-mode]').value='{actor}';q('[data-vi-mode]').dispatchEvent(new Event('change'))")
    wait("q('[data-vi-guide]').innerText.includes('衣领') && qa('.vr-card:not([hidden])').length===2")
    assert c.eval("!q('[data-vr-key]:checked') && !visible(q('[data-vq-batch]'))")
    c.eval("qa('[data-vr-key]')[0].click()")
    assert c.eval("!visible(q('[data-vf-start]'))")
    click('[data-vq-run]')
    wait("visible(q('[data-vq-run]')) && qa('.vi-history').length===2")
    assert c.eval("""(()=>{const face=q('[data-vf-item=face]');return face?.innerText.includes('证据分歧')
        && face.innerText.includes('四帧带图') && face.querySelector('.chip').innerText.includes('证据不足')
        && !face.closest('.vi-history').querySelector('[data-dq-mark]')})()"""), "角色分歧交由人工复核"
    face = f'[data-vi-id="{actor}"] [data-vf-item=face]'
    assert c.eval(f"q('{face} [data-vb-status=pending] [data-vb-verdict=angle]') && !q('{face} [data-vb-learn]')"), "缺单侧证据不能授权"
    click("[data-vb-next=pending]")
    assert c.eval(f"document.activeElement===q('{face} .vb-review')"), "待办定位到角色"
    click(face+" summary")
    click(face+" [data-vb-verdict=angle]")
    wait(f"visible(q('{face} [data-vb-status=reviewed]')) && !q('[data-vq-run]').hidden")
    assert c.eval(f"q('{face}').innerText.includes('正常视角') && !q('[data-vf-item=outfit]').innerText.includes('正常视角')"), "反馈只落在角色"
    now = bc.api(f"/api/compositions/{cid}/quality", token)["report"]["visual"]
    assert now["review"]["reviewed"] == 1 and now["feedback"][0]["asset_id"] == actor and len(calls) == 6
    assert c.eval("q('.vq-panel').scrollWidth<=q('.vq-panel').clientWidth+1")
    bc.capture(c, out, "feedback-mobile")
    click(face+" summary")
    click(face+" [data-vb-verdict=undo]")
    wait("!q('[data-vq-run]').hidden")
    assert c.eval(f"!!q('{face} [data-vb-status=pending]')") and len(calls) == 6, "撤回后重新排队"
    assert "feedback" not in bc.api(f"/api/compositions/{cid}/quality", token)["report"]["visual"]
    click(face+" [data-vs-form] summary")
    click(face+" [data-vs-save]")
    assert c.eval(f"q('{face} [data-vs-form] [role=status]').innerText.includes('先独立选择')"), "不能代填人工判据"
    c.eval(f"q('{face} [data-vs-truth]').value='clear';q('{face} [data-vs-kind]').value='identity'")
    click(face+" [data-vs-save]")
    wait(f"q('{face} [data-vs-form] [role=status]').innerText.includes('已保存')")
    assert len(calls) == 6
    click('[data-vi-reuse]')
    wait("q('[data-vi-guide]').innerText.includes('轮廓') && !q('[data-vq-run]').disabled")
    assert c.eval("qa('[data-vi-frame]')[1].value==='4' && !q('[data-vr-key]:checked')")
    c.eval("q('.vr-card:not([hidden]) input').click()")
    c.eval("qa('[data-vi-frame]')[1].value='3';qa('[data-vi-frame]')[1].dispatchEvent(new Event('change'))")
    wait("!q('[data-vf-start]').disabled && visible(q('[data-vf-budget]'))")
    click('[data-vf-start]')
    wait("visible(q('[data-vf-start]'))")
    assert len(calls) == 8 and c.eval("q('.vq-message').innerText.includes('新增 2 次')"), "矛盾仅追加一次"
    assert c.eval("""q('[data-vf-item=prop]').innerText.includes('依据') ||
        q('[data-vf-item=prop]').innerText.includes('理由写出了差异')""")
    click('[data-vf-paired] summary')
    assert c.eval("q('[data-vf-view=full]').innerText.includes('未见疑点') && q('[data-vf-view=crop]').innerText.includes('疑点')")
    assert c.eval("q('.vq-panel').scrollWidth<=q('.vq-panel').clientWidth+1")
    bc.capture(c, out, "fusion-mobile")
    click('[data-vf-start]')
    wait("visible(q('[data-vf-start]'))")
    assert len(calls) == 8 and c.eval("q('.vq-message').innerText.includes('新增 0 次')"), "复用不重复推理"
    bc.viewport(c, 1440, 930)
    click('[data-vq-step="1"]')
    wait("qa('[data-vr-key]').length===2")
    assert c.eval("!q('[data-vi-mode]').value && !visible(q('.vi-editor'))")
    assert c.eval("!q('[data-vr-key]:checked') && visible(q('[data-vq-batch]'))")
    # 隔离库内把红伞原图替换成另一张，切回时必须保留旧凭据、提示换图且不默认勾选。
    Image.new("RGB", (150, 110), "blue").save(prop_file, format="PNG")
    click('[data-vq-step="-1"]')
    wait("q('[data-vr-note]')?.innerText.includes('历史参考图已变更')")
    assert c.eval("!q('[data-vr-key]:checked') && q('.vq-result .vr-receipt').innerText.includes('参B 红伞')")
    assert len(calls) == 8
    click("[data-vq-back]")
    wait("visible(q('[data-vq-open]'))")
    click("[data-vs-open]")
    wait("!!q('[data-vs-row]')")
    assert c.eval("q('[data-vs-row]').innerText.includes('角色替换 · 明确正常') && qa('[data-vs-mode]').length===7")
    assert c.eval("q('[data-vs-mode=crop]').innerText.includes('100.0%') && q('[data-vs-mode=full] td').innerText==='0/1'"), "局部误报与缺失全幅分开"
    click("[data-vs-row] summary")
    assert c.eval("q('[data-vs-row]').innerText.includes('短发穿黄衣')")
    click("[data-vs-preview]")
    wait("qa('[data-vs-frames] .vq-strip img').filter(i=>i.naturalWidth).length===4")
    click('[data-vs-frames] [data-vq-seek="2"]')
    assert c.eval("q('.vs-focus img')?.src===qa('[data-vs-frames] .vq-strip img')[2].src"), "样本定位原片第三帧"
    bc.viewport(c, 390, 844)
    wait("q('.vs-library').scrollWidth<=q('.vs-library').clientWidth+1")
    bc.capture(c, out, "sample-mobile")
    click(".vs-library [name=common]")
    wait("visible(q('.vs-library [name=common]'))")
    assert c.eval("!q('[data-vs-row]') && q('[data-vs-export]').disabled"), "共同样本排除缺视角"
    click(".vs-library [name=common]")
    wait("!!q('[data-vs-row]')")
    click("[data-vs-row] summary")
    click("[data-vs-remove]")
    click("[data-vs-no]")
    assert c.eval("!!q('[data-vs-row]') && !q('[data-vs-yes]')")
    click("[data-vs-remove]")
    click("[data-vs-yes]")
    wait("q('[data-vs-results]').innerText.includes('当前范围没有样本')")
    assert not bc.api(f"/api/projects/{pid}/quality/samples",token)["items"] and len(calls) == 8
    bc.viewport(c, 1440, 930)
    click("[data-vq-back]")
    click("[data-vq-open]")
    wait("visible(q('.vq-result [data-vq-item=prop] [data-vq-seek]'))")
    click(".vq-result [data-vq-item=prop] [data-vq-seek]")
    wait("!visible(q('.dq-dialog')) && !q('.cp-video').seeking")
    assert abs(c.eval("q('.cp-video').currentTime*1000")-risk["start_ms"]) < 10, "证据定位到图三"
    click("[data-quality-open]")
    wait("q('.vq-bar')?.innerText.includes('1 组原有疑点尚未排除')")
    # 保留真实接口，延后首次问题列表响应，稳定复现视频先于列表就绪的情况。
    c.eval("""import('/js/api.js').then(({api})=>{
        const read=api.reviewIssues;
        api.reviewIssues=async (...args)=>{
            api.reviewIssues=read;
            const hold=new Promise(resolve=>{window.releaseIssues=resolve});
            const data=await read(...args);
            await hold;
            return data;
        };
    })""")
    click("[data-dq-code=visual_prop] [data-dq-mark]")
    wait("visible(q('[data-dq-target] [data-dq-mark]')) && q('[data-issue-screen] video')?.readyState>=2")
    click("[data-dq-target] [data-dq-mark]")
    assert c.eval("typeof window.releaseIssues==='function' && q('.dq-dialog').innerText.includes('正在核对画面问题')"), "等待问题列表"
    if close_pending:
        click("[data-dq-close]")
    c.eval("window.releaseIssues()")
    if close_pending:
        wait("!q('[data-ri-add]').hidden")
        assert c.eval("!q('.ri-editor textarea') && !visible(q('.ri-layer')) && !visible(q('.dq-dialog'))")
        print("通过 · 等待期间关闭不弹出草稿")
        return
    wait("visible(q('.ri-layer')) && !visible(q('.dq-dialog'))")
    assert c.eval("q('.ri-editor textarea').value.includes('道具疑点')")
    assert abs(c.eval("q('.ri-editor [name=start]').value*1000") - risk["start_ms"]) < 1
    assert not bc.api(f"/api/jobs/{jid}/review-issues", token)["items"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 复现道具、逐组保存、中断续查、手动停止、窄屏、参考图选择、局部选框与保留四帧、同组对照、证据定位与审核草稿")


MUTATIONS = {
    "truth": ("if (!truth) {", "if (false) {", "不能代填人工判据"),
    "common": ("exportButton.disabled = !data.items.length", "exportButton.disabled = false", "共同样本排除缺视角"),
    "rate": ("rate(s.false_alarm,s.negative)", "rate(s.hit,s.positive)", "局部误报与缺失全幅分开"),
    "feedback": ("&& !report.confirmed_at", "&& false && !report.confirmed_at", "缺单侧证据不能授权"),
    "queue": ("locateItem(row.asset_id, row.code)?.focus()", "select.focus()", "待办定位到角色"),
    "budget": ("const canPair = refCount === 1", "const canPair = refCount >= 0", "无参考图禁用按需检查"),
    "fusion": ("regionResults(saved, report.visual?.fusion", "regionResults(saved, []", "角色分歧交由人工复核"),
    "supplement": ("if (!next.adaptive?.next || report.truncated)", "if (true)", "矛盾仅追加一次"),
    "pending": ("await issues.ready;", "/* 跳过问题读取 */", "等待问题列表"),
    "truncated": (" && !r.visual?.regions?.length", "", "仅局部的截断报告仍可重查"),
    "region": ("!!regionId || running || !!refCount", "running || !!refCount", "局部禁用批量"),
    "preserve": ("if (!region) done.set", "if (true) done.set", "局部不覆盖四帧"),
    "reference": ("running || !!refCount || !todo()", "running || !todo()", "选图仅用于本组"),
    "comparison": ("other.references?.length ? '带参考图' : '仅四帧'", "'带参考图'", "显示带图与无图对照"),
    "order": ("|| groups[0]", "|| groups[1]", "隔镜道具优先"),
    "frame": ("seek(selected.times_ms[Number(b.dataset.vqSeek)])", "seek(selected.times_ms[0])", "证据定位到图三"),
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--close-pending", action="store_true")
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    module = "delivery-quality" if args.mutation == "pending" else "visual-quality"
    if args.mutation in {"truth", "common", "rate"}:
        module = "visual-samples"
    patch = bc.mutated_frontend(f"js/{module}.js", *change[:2]) if change else nullcontext()
    with patch as frontend, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (browser, session):
        with local_server() as (port, calls):
            try:
                check(browser, session, port, calls, args.output, args.close_pending)
            except AssertionError as exc:
                if not change or str(exc) != change[2]:
                    raise
                print("已拦截临时变异", change[2])
            else:
                assert not change, "变异未检出"
