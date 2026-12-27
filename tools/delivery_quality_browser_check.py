"""交付质检真浏览器验收。空库实合成，变异仅修改临时前端副本。"""
import argparse
from contextlib import nullcontext
from pathlib import Path

import production_browser_check as bc


def check(c, token, out):
    import worker
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    def wait(expr):
        if not bc.wait_for(c, expr, 8):
            bc.capture(c, out, "failed")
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
    click("[data-dq-code=black] [data-dq-mark]")
    wait("visible(q('#job-review-detail [data-dq-target] [data-dq-mark]'))")
    wait("q('[data-issue-screen] video')?.readyState>=2 && !q('.ri-count')?.innerText.includes('加载')")
    click("[data-dq-target] [data-dq-mark]")
    wait("visible(q('.ri-layer')) && !visible(q('.dq-dialog'))")
    assert c.eval("q('.ri-panel textarea').value.includes('连续黑场')"), "质检问题草稿"
    assert int(c.eval("q('.ri-panel [name=start]').value*1000")) == start
    assert c.eval("q('.ri-panel [name=end]').value*1000") > start
    assert not bc.api(f"/api/jobs/{comp['job_id']}/review-issues", token)["items"]
    bc.capture(c, out, "draft")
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


MUTATIONS = {
    "ready": ('data-quality-open aria-haspopup="dialog" disabled', 'data-quality-open aria-haspopup="dialog"', "未就绪的交付入口"),
    "time": ("seekMedia(player, startMs / 1000, signal)", "seekMedia(player, 0, signal)", "黑场定位毫秒"),
    "draft": ("`交付质检 · ${f.title} · ${f.detail} `", "'丢失'", "质检问题草稿"),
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
