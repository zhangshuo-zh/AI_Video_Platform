"""真浏览器检查本集待办、分组与跨模块落点。使用空库，变异只改临时前端副本。"""
import argparse
from contextlib import nullcontext
from pathlib import Path

import production_browser_check as bc


def check(c, token, out):
    from db import get_conn
    from repositories.jobs import jobs
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    def wait(expr):
        assert bc.wait_for(c, expr, 8), (expr, c.eval("""[location.hash,window.__errs,
            q('#pb-shot-tasks')?.innerText, q('.toast')?.innerText, document.body.innerText.slice(-260)]"""))

    def click(selector):
        wait(f"visible(q('{selector}'))")
        c.eval(f"q('{selector}').click()")

    def ready():
        wait("!!q('[data-plan-start]') && !q('.pt-filters [role=status]').innerText.includes('正在')")

    uid = bc.mc._admin_id()
    pid = post("/api/projects", name="镜头接力")["id"]
    other, eid = [post(f"/api/projects/{pid}/episodes", title=title)["id"] for title in ["序章", "雨幕"]]
    sids = [post(f"/api/episodes/{eid}/shots", summary=name, prompt=name, duration=2)["id"]
            for name in ["开场", "回头", "合伞"]]
    video = _make_approved_video(pid, eid, sids[0], uid, "green")
    jid = video["id"]
    review = bc.api(f"/api/jobs/{jid}/review", token)
    for name, assigned in [("检查 <em>伞柄</em>", uid), ("未指派的背景", None)]:
        issues = post(f"/api/jobs/{jid}/review-issues", base_version=review["base_version"], artifact_index=0,
                      start_ms=100, x=.33, y=.46, note=name, assignee_id=assigned)
        if assigned:
            mine = issues["items"][0]["id"]

    # 模拟历史结果未知，不派发任何云端作业。再排一条不同镜头，避免号数误撞。
    params = dict(project_id=pid, episode_id=eid, capability="video", kind="video_cloud",
                  execution_mode="cloud", provider_code="mock", model_code="mock-1")
    queued, unknown = [jobs.create({**params, "shot_id": sid})["id"] for sid in sids[1:]]
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='needs_attention' WHERE id=?", (unknown,))
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    bc.viewport(c, 1440, 930)
    bc.mc.go(c, bc.BASE + "/#overview")
    click('.page-head [data-go=production]')
    ready()
    assert c.eval("q('[data-lead]').dataset.lead") == "attention", "核对优先"
    assert c.eval("qa('[data-task-group=attention] li').length===1 && !q('[data-task-group=failed],#pb-retry-failed')")
    assert c.eval("q('[data-plan-filter=action]').innerText.trim()") == "待处理 3"
    assert c.eval("q('[data-plan-filter=wait]').innerText.trim()") == "进行中 1"
    bc.capture(c, out, "queue")
    click("[data-plan-start]")
    wait("visible(q('#gen-drawer-close')) && !!q('.pt-trail button')")
    assert c.eval("q('#gen-drawer-title').innerText") == f"作业 #{unknown}", "核对指定作业"
    click("#gen-drawer-close")
    wait("!visible(q('#gen-drawer-close'))")
    click(".pt-trail button")
    ready()
    click("[data-plan-filter=wait]")
    assert c.eval("q('[data-lead]').innerText").find(f"#{queued}") >= 0
    assert c.eval("!q('[data-task-group=attention]')")
    print("通过 · 未知作业只列一次，打开对应抽屉，返回后查看另一条排队作业", flush=True)

    click("[data-plan-filter=mine]")
    assert c.eval("qa('[data-task-group=issues] li').length") == 1, "仅本人问题"
    assert c.eval("q('[data-lead]').innerText.includes('<em>伞柄</em>') && !q('[data-lead] em')")
    bc.viewport(c, 390, 844)
    wait("""[q('.pt-queue'),q('.pt-lead'),q('.pt-filters')].every(box=>
         box.scrollWidth<=box.clientWidth+1 && box.getBoundingClientRect().right<=innerWidth+1)""")
    bc.capture(c, out, "queue-mobile")
    click("[data-plan-start]")
    wait(f"visible(q('[data-iw-item=\"{mine}\"][open] [data-iw-dispatch]'))")
    click(f'[data-iw-item="{mine}"] [data-iw-dispatch]')
    wait("q('[data-lead]')?.innerText.includes('返工中')")
    click("[data-iw-close]")
    assert c.eval("q('[data-plan-filter=mine]').getAttribute('aria-pressed')==='true'")
    print("通过 · 仅指派给我、标注转义、窄屏无裁切、派发后同步状态", flush=True)

    bc.viewport(c, 1440, 930)
    c.eval("""(async()=>{const {api}=await import('/js/api.js');window.original=api.issueWork;
        api.issueWork=async()=>{throw Error('模拟中断')};window.api=api})()""")
    click("[data-plan-refresh]")
    wait("!!q('#pb-shot-tasks [role=alert]') && !!q('[data-lead=attention]')")
    assert not c.eval("!!q('[data-task-group=issues]')")
    c.eval("api.issueWork=original")
    click("[data-plan-refresh]")
    wait("!!q('[data-task-group=issues]') && !q('#pb-shot-tasks [role=alert]')")
    assert len(jobs.list([pid], episode_id=eid)) == 3
    # 旧集的异步结果晚到时，不应把上一集的问题再画回来。
    c.eval("""api.issueWork=(...args)=>new Promise(resolve=>{window.release=()=>resolve(original(args[0]))})""")
    click("[data-plan-refresh]")
    wait("!!window.release && !!q('[data-lead=attention]')")
    c.eval("api.issueWork=original")
    click(f'[data-ep="{other}"]')
    wait(f"+q('#pb-episode').value==={other} && visible(q('[data-lead=script]'))")
    c.eval("release()")
    wait("!q('.pt-filters [role=status]').innerText.includes('正在')")
    assert c.eval("!q('[data-task-group=issues], [data-task-group=attention], .pt-trail')")
    click("[data-plan-start]")
    wait("visible(q('#doc-import')) && visible(q('.pt-trail button'))")
    assert c.eval("q('.pt-trail').innerText.includes('第 1 集')")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 断网保留其他待办、重读恢复、切集隔离和空集导入，未新增作业", flush=True)


MUTATIONS = {
    "job": ("production-plan.js", "module: 'generate', job_id: job", "module: 'generate', job_id: job - 1",
            "核对指定作业"),
    "mine": ("production-queue.js", "filter === 'mine' ? item.mine", "filter === 'mine' ? !!item.issueId",
             "仅本人问题"),
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    patch = bc.mutated_frontend("js/" + change[0], *change[1:3]) if change else nullcontext()
    with patch as frontend, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (browser, session):
        try:
            check(browser, session, args.output)
        except AssertionError as exc:
            if not change or str(exc) != change[3]:
                raise
            print("已拦截临时变异", change[3])
        else:
            assert not change, "变异未检出"
