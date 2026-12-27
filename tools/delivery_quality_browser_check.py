"""交付质检真浏览器验收。空库实合成，变异仅修改临时前端副本。"""
import argparse
import json
from contextlib import nullcontext
from pathlib import Path

import production_browser_check as bc


def check(c, token, out):
    import worker
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    def wait(expr, name=None):
        if bc.wait_for(c, f"Boolean({expr})", 8) is not True:
            bc.capture(c, out, "failed")
            if name:
                raise AssertionError(name)
            raise AssertionError((expr, c.eval("""[location.hash,window.__errs,
                q('.dq-dialog')?.innerText,document.body.innerText.slice(-220)]""")))

    def click(selector):
        wait(f"visible(q('{selector}'))")
        c.eval(f"q('{selector}').click()")

    def read():
        return bc.api(url, token)["report"]

    uid = bc.mc._admin_id()
    pid = post("/api/projects", name="交付检查验收")["id"]
    eid = post(f"/api/projects/{pid}/episodes", title="片尾留黑")["id"]
    for color in ["blue", "black"]:
        sid = post(f"/api/episodes/{eid}/shots", summary=color, prompt=color, duration=2)["id"]
        _make_approved_video(pid, eid, sid, uid, color, seconds=2)
    comp = post(f"/api/projects/{pid}/compositions", episode_id=eid, width=640, height=360, fps=24)
    assert worker.run_once("qc") == comp["job_id"]
    url = f"/api/compositions/{comp['id']}/quality"
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    bc.viewport(c, 1440, 930)
    # 首次加载时版本列表先出现，质检与审核必须等本版来源校验完成。
    bc.mc.go(c, bc.BASE + "/#delivery")
    wait("!!window.releaseDesk && !!q('[data-quality-open]')")
    assert c.eval("q('[data-quality-open]').disabled && q('[data-ship-review]').disabled"), "未就绪的交付入口"
    c.eval("window.releaseDesk()")
    wait("visible(q('[data-ship-review]'))")
    click("[data-quality-open]")
    wait("visible(q('.dq-intro'))")
    assert c.eval("window.qcPosts") == 0
    click("[data-dq-close]")
    wait("q('.dq-dialog').hidden")
    print("通过 · 交付台慢响应期间禁用入口，就绪后首次点击打开质检且不提交")
    bc.mc.go(c, bc.BASE + "/#composition")
    click("[data-quality-cut]")
    wait("q('.cp-video')?.readyState>=2")
    wait("visible(q('[data-dq-run]'))")
    assert read() is None and c.eval("q('.dq-intro')?.innerText.includes('尚未检查')")
    c.eval("q('[data-dq-run]').click();q('[data-dq-run]').click()")
    wait("visible(q('[data-dq-code=black] [data-dq-seek]'))")
    assert c.eval("window.qcPosts") == 1
    assert c.eval("q('[data-quality-cut]').innerText.includes('提示')")
    assert c.eval("qa('[data-dq-section]').length") == 6
    report = read()
    start = next(f["start_ms"] for f in report["findings"] if f["code"] == "black")
    assert 1900 < start < 2200
    bc.capture(c, out, "findings")
    click("[data-dq-code=black] [data-dq-seek]")
    wait("!visible(q('.dq-dialog')) && !q('.cp-video').seeking")
    assert abs(c.eval("q('.cp-video').currentTime") * 1000 - start) < 10, "黑场定位毫秒"
    print("通过 · 未主动检查不启动扫描，连点只提交一次，真实黑场定位", start, flush=True)

    bc.mc.go(c, bc.BASE + "/#production")
    wait("visible(q('[data-lead=quality]'))")
    click("[data-plan-start]")
    wait("visible(q('.dq-dialog [data-dq-download]'))")
    assert c.eval("q('.dq-dialog .modal-head').innerText").find(f"#{comp['job_id']} ") >= 0
    click("[data-dq-cuts]")
    wait("visible(q('#ct-pair'))")
    click("[data-ct-close]")
    wait("!visible(q('.ct-dialog'))")
    click("[data-quality-open]")
    c.eval("""import('/js/api.js').then(({api})=>{
      const read=api.reviewIssues;
      api.reviewIssues=async (...args)=>{
        api.reviewIssues=read;
        const gate=new Promise(resolve=>window.releaseIssues=resolve);
        const data=await read(...args);
        await gate;
        return data;
      };
    })""")
    click("[data-dq-code=black] [data-dq-mark]")
    wait("visible(q('#job-review-detail [data-dq-target] [data-dq-mark]'))")
    wait("window.releaseIssues && q('[data-issue-screen] video')?.readyState>=2")
    assert c.eval("!q('.ri-editor textarea')"), "等待期间不提前标记"
    c.eval("window.releaseIssues()")
    wait("q('[data-issue-screen] video')?.readyState>=2 && !q('.ri-count')?.innerText.includes('加载')")
    wait("visible(q('.ri-layer')) && !visible(q('.dq-dialog'))", "同版质检一次直达未保存草稿")
    wait("document.activeElement===q('.ri-layer')", "标记焦点不落在隐藏报告")
    assert c.eval("q('.ri-panel textarea').value.includes('连续黑场')"), "质检问题草稿"
    assert int(c.eval("q('.ri-panel [name=start]').value*1000")) == start
    assert c.eval("q('.ri-panel [name=end]').value*1000") > start
    assert not bc.api(f"/api/jobs/{comp['job_id']}/review-issues", token)["items"]
    wait("!q('[data-issue-screen] video').seeking && q('[data-issue-screen] video').readyState>=2")
    pixel = c.eval("""(()=>{
      const canvas=document.createElement('canvas');
      canvas.width=canvas.height=1;
      const ctx=canvas.getContext('2d');
      ctx.drawImage(q('[data-issue-screen] video'),0,0,1,1);
      return Array.from(ctx.getImageData(0,0,1,1).data).slice(0,3);
    })()""")
    print("标记草稿时刻与像素", start, c.eval("q('[data-issue-screen] video').currentTime"), pixel, flush=True)
    assert len(pixel) == 3 and max(pixel) < 12, "标记草稿显示黑场首帧"
    bc.capture(c, out, "draft")
    print("通过 · 质检一次直达草稿，保持原疑点、区间与人工保存", flush=True)
    click("[data-ri-cancel]")
    issue_url = f"/api/jobs/{comp['job_id']}/review-issues"
    assert not bc.api(issue_url, token)["items"]
    click("[data-quality-open]")
    click("[data-dq-code=black] [data-dq-mark]")
    wait("visible(q('.ri-layer')) && !visible(q('.dq-dialog'))")
    end = round(c.eval("q('.ri-panel [name=end]').value*1000"))
    click(".ri-layer")
    click(".ri-editor [type=submit]")
    wait("visible(q('[data-ri-locate]'))")
    issue, = bc.api(issue_url, token)["items"]
    assert (issue["start_ms"], issue["end_ms"]) == (start, end)
    assert '连续黑场' in issue["note"]
    click("[data-quality-open]")
    wait("visible(q('[data-dq-confirm]'))")
    bc.viewport(c, 390, 844)
    wait("""[q('.dq-dialog .modal-box'),q('.dq-dialog .modal-body'),q('.dq-dialog .modal-actions')].every(box=>
            box.scrollWidth<=box.clientWidth+1 && box.getBoundingClientRect().right<=innerWidth+1)""")
    bc.capture(c, out, "phone")
    click("[data-dq-confirm]")
    assert c.eval("q('.dq-dialog [role=status]').innerText.includes('理由')")
    assert not read()["confirmed_at"]
    c.eval("""q('[data-dq-reason]').value='确认 <i>留黑</i> 与静帧'""")
    click("[data-dq-confirm]")
    wait("visible(q('.dq-note'))")
    assert c.eval("!q('.dq-note i') && !q('[data-dq-confirm]')")
    assert read()["confirmed_at"] and not bc.api(f"/api/jobs/{comp['job_id']}/review", token)["signatures"]
    click("[data-dq-close]")
    bc.viewport(c, 1440, 930)
    bc.mc.go(c, bc.BASE + "/#production")
    wait("visible(q('[data-task-group=issues]')) && visible(q('[data-task-group=sign]'))")
    assert not c.eval("!!q('[data-task-group=quality]')")
    saved, = bc.api(issue_url, token)["items"]
    assert saved == issue and not saved["resolved_at"] and not saved["dispatched"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 待办直达、跨镜对照、问题区间保存、窄屏、复核后保留画面问题且未签字", flush=True)
    handoff_guards(c, bc.api(url, token), click, wait, out)
    assert bc.api(issue_url, token)["items"] == [issue]
    assert not bc.api(f"/api/jobs/{comp['job_id']}/review", token)["signatures"]


def handoff_guards(c, data, click, wait, out):
    """错版和权限变化留在报告。仅从实际交付入口发起的标记恢复到同版同帧。"""
    pid, eid, cid, jid = (data[k] for k in ("project_id", "episode_id", "composition_id", "job_id"))
    report = data["report"]
    index = next(i for i, item in enumerate(report["findings"]) if item["code"] == "black")
    mark = {"episodeId": eid, "jobId": jid, "version": data["version"], "sha256": data["sha256"]}
    context = {"origin": "quality", "projectId": pid, "compositionId": cid,
               "mark": mark, "index": index, "token": report["token"]}
    def open_review(change):
        dest = {"module": "review", "sub": 1, "project_id": pid, "episode_id": eid,
                "job_id": jid, "reviewReturn": {**context, **change}}
        c.eval("window.previous=q('.dq-dialog');import('/js/goto.js').then(({gotoEntry})=>gotoEntry("
               + json.dumps(dest) + "))")

    for change, label in [
        ({"token": "stale"}, "报告令牌变化阻止旧标记"),
        ({"mark": {**mark, "episodeId": eid + 1}}, "不同分集阻止旧标记"),
        ({"mark": {**mark, "sha256": "different"}}, "文件摘要变化阻止旧标记"),
        ({"mark": {**mark, "jobId": jid + 1}}, "不同作业阻止旧标记"),
    ]:
        open_review(change)
        wait("""q('.dq-dialog')!==previous && visible(q('.dq-dialog')) &&
                q('.dq-dialog [role=status]')?.textContent.includes('已更换')""", label)
        assert c.eval("!q('[data-dq-target]') && !q('.ri-editor textarea')"), label
        print("通过 ·", label, flush=True)
        click("[data-dq-close]")

    c.eval("""Promise.all([import('/js/api.js'),import('/js/store.js')]).then(([{api},{store}])=>{
      const read=api.reviewIssues;
      api.reviewIssues=async (...args)=>{
        api.reviewIssues=read;
        const gate=new Promise(resolve=>window.revokeSign=()=>{
          const can=store.can.bind(store);
          store.can=code=>code!=='review:sign' && can(code);
          resolve();
        });
        const data=await read(...args);
        await gate;
        return data;
      };
    })""")
    open_review({})
    wait("window.revokeSign && q('.dq-dialog [role=status]')?.textContent.includes('正在核对画面问题')")
    c.eval("window.revokeSign()")
    wait("q('.dq-dialog [role=status]')?.textContent.includes('审核权限') && !q('.ri-editor textarea')",
         "等待期间收回签字权限不打开草稿")
    print("通过 · 等待期间收回签字权限不打开草稿", flush=True)
    bc.mc.go(c, bc.BASE + f"/#delivery/0/a{cid}")
    wait("!!window.releaseDesk")
    c.eval("window.releaseDesk()")
    wait("q('[data-quality-open]')?.disabled===false")
    click("[data-quality-open]")
    wait("visible(q('[data-dq-code=black] [data-dq-mark]'))")
    # 真实报告先到，令播放器稍后才公布元数据，覆盖另一种加载次序。
    c.eval("""import('/js/api.js').then(({api})=>{
      const read=api.deliveryQuality;
      api.deliveryQuality=async (...args)=>{
        api.deliveryQuality=read;
        const video=q('[data-issue-screen] video');
        if(video.readyState<1) await new Promise(resolve=>video.addEventListener('loadedmetadata',resolve,{once:true}));
        Object.defineProperty(video,'readyState',{value:0, configurable:true});
        window.publishVideo=()=>{delete video.readyState;video.dispatchEvent(new Event('loadedmetadata'))};
        return read(...args);
      };
    })""")
    click("[data-dq-code=black] [data-dq-mark]")
    wait("q('.dq-dialog [role=status]')?.textContent.includes('等待本版视频')", "等待视频元数据")
    assert c.eval("!q('.ri-editor textarea') && q('[data-go-delivery]').innerText.includes('返回交付中心')")
    c.eval("window.publishVideo()")
    wait("visible(q('.ri-layer')) && !visible(q('.dq-dialog'))", "元数据就绪后进入草稿")
    video = "q('[data-issue-screen] video')"
    wait(f"{video}.readyState>=2 && !{video}.seeking")
    bc.capture(c, out, "delivery-draft")
    click("[data-ri-cancel]")
    c.eval(f"{video}.currentTime=2.5")
    wait(f"!{video}.seeking && Math.abs({video}.currentTime-2.5)<.01")
    click("[data-go-delivery]")
    wait(f"""q('[data-ship]')?.dataset.ship==='{cid}' && q('[data-quality-open]')?.disabled===false &&
          !q('.ship-desk video').seeking && Math.abs(q('.ship-desk video').currentTime-2.5)<.01""",
         "质检回到同一交付版本与播放器位置")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 等待元数据、取消后返回交付同版同帧，未增问题或签字", flush=True)


MUTATIONS = {
    "ready": ('data-quality-open aria-haspopup="dialog" disabled', 'data-quality-open aria-haspopup="dialog"', "未就绪的交付入口"),
    "time": ("seekMedia(player, startMs / 1000, signal)", "seekMedia(player, 0, signal)", "黑场定位毫秒"),
    "draft": ("`交付质检 · ${f.title} · ${f.detail} `", "'丢失'", "质检问题草稿"),
    "handoff": ("if (button) startDraft(button, true);", "if (button) return;", "同版质检一次直达未保存草稿"),
    "episode": ("source.episodeId === data.episode_id", "true", "不同分集阻止旧标记"),
    "hash": ("source.sha256 === data.sha256", "true", "文件摘要变化阻止旧标记"),
    "media": ("player?.isConnected && !player.error && player.readyState < 1", "false", "等待视频元数据"),
    "pixel": ("requested !== f.start_ms", "false", "标记草稿显示黑场首帧"),
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    target = "js/views/delivery.js" if args.mutation == "ready" else "js/delivery-quality.js"
    patch = bc.mutated_frontend(target, *change[:2]) if change else nullcontext()
    recorder = bc.FORM_RECORDER + """
    window.qcPosts=0;
    const send=window.fetch;
    window.fetch=(u,i)=>{
      if (i?.method==='POST' && String(u).endsWith('/quality')) window.qcPosts++;
      if (location.hash.startsWith('#delivery') && !window.releaseDesk &&
          String(u).endsWith('/delivery')) {
        return new Promise(resolve=>{ window.releaseDesk=resolve; }).then(()=>send(u,i));
      }
      return send(u,i);
    };"""
    with patch as frontend, bc.isolated_browser(recorder, frontend=frontend) as (browser, session):
        try:
            check(browser, session, args.output)
        except AssertionError as exc:
            if not change or str(exc) != change[2]:
                raise
            print("已拦截临时变异", change[2])
        else:
            assert not change, "变异未检出"
