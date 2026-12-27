"""智能体与五个中心的跨页验收。临时空库，只在本地模拟历史记录和并发改参。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import agents_browser_check as ag
import production_browser_check as bc

RECORD = (
    bc.FORM_RECORDER
    + """
window.signatures=[];
const send=window.fetch;
window.fetch=async (input,init={})=>{
  const url=new URL(input.url||input,location.href);
  if(url.origin!==location.origin)throw Error('禁止外连');
  if(!url.pathname.endsWith('/review-sign'))return send(input,init);
  const receipt={body:JSON.parse(init.body)};
  signatures.push(receipt);
  const response=await send(input,init);
  receipt.status=response.status;
  return response;
};
"""
)

MUTATIONS = [
    (
        "workspace/agent-links.js",
        "'返回智能体 #' + ref.run",
        "'返回智能体 #' + (ref.run + 10)",
        "production 返回入口对应原任务",
    ),
    (
        "views/review-actions.js",
        "base_version: detail.args_hash",
        "base_version: 'wrong-version'",
        "提交的是所见参数指纹",
    ),
]


def seed(token):
    from db import get_conn
    from repositories.agents import agent_runs as runs
    from repositories.jobs import jobs

    admin = {"id": bc.mc._admin_id()}
    first = ag.seed_scene(admin)
    second = ag.seed_scene(admin)
    pid, eid = first["project_id"], first["episode_id"]
    plan = first["plan"]

    def make_run(scene, title):
        run = runs.create(
            dict(
                project_id=scene["project_id"],
                episode_id=scene["episode_id"],
                goal=title,
                created_by=admin["id"],
            )
        )
        rid = run["id"]
        runs.set_plan(rid, plan)
        runs.set_plan_status(rid, "ready")
        for index, s in enumerate(plan):
            runs.add_step(
                rid,
                index + 1,
                tool_code=s["tool"],
                args=s["args"],
                args_hash=s["args_hash"],
                risk=s["risk"],
                status="awaiting_approval" if index else "succeeded",
                approval_expires_at="2099-01-01 00:00:00" if index else None,
            )
        return rid, runs.steps(rid)

    # 目标位于第二页。旧步骤仍在等审，目标离队后它正好会成为游标第一条。
    rid, steps = make_run(first, "第二页的目标任务")
    for i in range(56):
        make_run(first, f"第 {i + 1} 组审批")
    other, cross = make_run(second, "外项目审批 · 验证切换")
    job = jobs.create(
        dict(
            project_id=pid,
            episode_id=eid,
            capability="image",
            kind="image",
            model_code="本机记录",
            provider_code="mock",
            execution_mode="local",
            prompt_snapshot="智能体跨页回归",
        )
    )["id"]
    with get_conn() as db:
        db.execute("UPDATE job SET status='failed',error_message='本机样本' WHERE id=?", (job,))
    runs.update_step(steps[0]["id"], {"job_id": job})
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return dict(
        pid=pid,
        rid=rid,
        sid=steps[1]["id"],
        fingerprint=steps[1]["args_hash"],
        job=job,
        other=other,
        other_step=cross[1]["id"],
        other_pid=second["project_id"],
        other_eid=second["episode_id"],
    )


def inspect(c, case, *, pid, rid, sid, fingerprint, job, other, other_step, other_pid, other_eid):
    from db import get_conn

    def ready(expression):
        ag.wait_ready(c, expression)

    def wait(selector):
        ready(f"q({json.dumps(selector)})")

    def click(selector):
        wait(selector)
        assert bc.P.click(c, selector) == "clicked", selector

    def check(label, expr):
        assert c.eval("Boolean(" + expr + ")") is True, (label, expr)
        print("通过", label, flush=True)

    def visible(selector):
        for width in (360, 768, 1440):
            bc.viewport(c, width, 860)
            c.eval(
                "q("
                + json.dumps(selector)
                + ").scrollIntoView({block:'center',behavior:'instant'})"
            )
            c.eval(
                "new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))"
            )
            state = c.eval(
                """(()=>{const el=q("""
                + json.dumps(selector)
                + """),r=el.getBoundingClientRect();
                return {overflow:document.documentElement.scrollWidth-innerWidth,left:r.left,right:r.right,
                  height:r.height,visible:el.getClientRects().length,width:innerWidth,
                  hit:el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))};})()"""
            )
            assert (
                state["visible"]
                and state["hit"]
                and state["left"] >= -1
                and state["right"] <= width + 1
                and state["overflow"] < 2
                and state["width"] == width
            ), (width, selector, state)
        print("通过 360 / 768 / 1440 像素可见且无横向溢出", selector)
        bc.viewport(c, 390, 860)

    bc.viewport(c, 390, 860)
    previous = c.eval("performance.timeOrigin")
    c.cmd("Page.navigate", url=bc.BASE + f"/?agent-links={case}#agents/0/a{rid}")
    link = f'[data-agent-links][data-run-id="{rid}"]'
    back = f'[data-back-agent="{rid}"]'
    step = f'[data-step-id="{sid}"][data-run-id="{rid}"]'
    bc.mc.wait_document(c, "agents", ".ax-center", previous)
    wait(link)
    for to, selector in [
        ("production", "#pb-agent-audit"),
        ("pipeline", ".page-head"),
        ("generate", "#job-modal"),
        ("monitor", "[data-run-link=back]"),
    ]:
        click(link + f" [data-agent-to={to}]")
        wait(selector)
        expected = "[data-run-link=back]" if to == "monitor" else back
        wait(expected)
        check(
            to + " 返回入口对应原任务",
            f"location.hash.startsWith('#{to}') && q({json.dumps(expected)}).innerText.endsWith('#{rid}')",
        )
        visible(expected)
        click(expected)
        wait(link)

    click(f'[data-goto-job="{job}"]')
    drawer = "#gen-drawer:not([hidden]) " + back
    wait(drawer)
    ready("q('#gen-drawer-title').getBoundingClientRect().right<=innerWidth")
    visible(drawer)
    check("作业抽屉匹配真实作业编号", f'q("#gen-drawer-title").textContent.endsWith("#{job}")')
    click(drawer)
    wait(link)
    print("通过 作业详情返回原任务")
    click(step)
    wait("#action-detail [data-sign=approved]")
    check(
        "第 57 条动作精准定位，不误选相邻项",
        f'qa("[data-agent-step]").length===1 && q("[data-agent-step].sel").dataset.agentStep==="{sid}"',
    )
    visible(back)
    c.eval(
        "(()=>{const note=q('#action-note');note.value='临时批注';note.dispatchEvent(new Event('input',{bubbles:true}));})()"
    )
    click("[data-action-page=all]")
    ready('qa("[data-open-action]").length===50')
    click("[data-action-page=next]")
    ready('qa("[data-open-action]").length===8')
    click("[data-open-action]")
    wait("#action-note")
    check("其他步骤不会继承批注", "q('#action-note').value===''")
    click(f'[data-open-action="{sid}"]')
    ready('q("#action-note")?.value==="临时批注"')
    print("通过 翻页定位及批注按步骤隔离")
    with get_conn() as db:
        db.execute("UPDATE agent_step SET args_hash=? WHERE id=?", ("4" * 64, sid))
    try:
        click("[data-sign=approved]")
        wait("[data-refresh-action]:not([hidden])")
        check(
            "提交的是所见参数指纹",
            f"signatures.length===1 && signatures[0].body.base_version==='{fingerprint}'",
        )
        check(
            "旧参数签字被拒并锁住重复提交",
            "signatures[0].status===409 && !q('[data-sign]:enabled')",
        )
        click("[data-refresh-action]")
        ready("q('#action-note')?.value==='' && q('[data-sign]:enabled')")
        check("刷新后使用新指纹", "q('#action-detail code').innerText==='4'.repeat(64)")
    finally:
        with get_conn() as db:
            db.execute("UPDATE agent_step SET args_hash=? WHERE id=?", (fingerprint, sid))
    click(back)
    wait(link)
    with get_conn() as db:
        db.execute("UPDATE agent_step SET status='expired' WHERE id=?", (sid,))
    click(step)
    wait(".ops-action-list .bar.warn")
    check("离队步骤不代签、不打开相邻记录", "!q('[data-agent-step],#action-detail,[data-sign]')")
    click(back)
    wait(link)
    print("通过 到期异常可返回运行")
    click("[data-ax-mode=pending]")
    external = f'[data-step-id="{other_step}"][data-run-id="{other}"]'
    wait(external)
    c.eval("""(async()=>{const {store}=await import('/js/store.js'); window.st=store;
        window.perms=store.permissions;store.permissions=perms.filter(p=>p!=='review:read');})()""")
    click(external)
    check(
        "收回审核读取权限后不能跳转外项目",
        f'st.currentId==={pid} && !st.switchingProject && location.hash.startsWith("#agents")',
    )
    c.eval("st.permissions=perms.filter(p=>p!=='review:sign');true")
    click(external)
    wait("#action-detail .kv")
    check(
        "跨项目及分集定位后仅显示对应步骤",
        f"st.currentId==={other_pid} && st.currentEpisodeId==={other_eid} && q('[data-agent-step].sel').dataset.agentStep==='{other_step}'",
    )
    check("只有审核阅读权限时不能签字", "!q('[data-sign], #action-note')")
    click(f'[data-back-agent="{other}"]')
    wait(f'[data-agent-links][data-run-id="{other}"]')
    check(
        "外项目返回对应任务", f"st.currentId==={other_pid} && location.hash.endsWith('/a{other}')"
    )
    c.eval("st.permissions=perms.filter(p=>p!=='job:read');true")
    click("[data-agent-links] [data-agent-to=pipeline]")
    check("作业权限已收回时，旧产线入口失效", 'location.hash.startsWith("#agents")')
    c.eval("st.permissions=perms; true")
    click(f'[data-goto-review][data-step-id="{other_step}"]')
    wait("#action-detail [data-sign=approved]")
    click("[data-sign=returned]")
    wait(".ops-action-list .bar.ok")
    check(
        "退回回执未虚报批准或已执行",
        "q('.ops-action-list .bar.ok').innerText.includes('本人退回') && !q('.ops-action-list .bar.ok').innerText.includes('批准已记下') && signatures.length===2",
    )
    click("[data-action-page=all]")
    ready("qa('[data-open-action]').length===2")
    check(
        "待签数排除已签但尚未被执行器处理的步骤",
        "q('[data-agent-anchor]').textContent.includes('共 2 项 · 待签 1')",
    )
    check("没有未处理脚本错误", "!window.__errs.length")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--classic", action="store_true")
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "0" if args.classic else "1"
    with tempfile.TemporaryDirectory() as tmp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "frontend") if args.mutations else None
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            data = seed(token)
            if front:
                for index, (file, original, broken, label) in enumerate(MUTATIONS):
                    path = (front / "js" / file).resolve(strict=True)
                    assert path.is_relative_to(front.resolve())
                    clean = path.read_text()
                    assert clean.count(original) == 1, original
                    path.write_text(clean.replace(original, broken))
                    try:
                        inspect(c, index, **data)
                    except AssertionError as exc:
                        if not exc.args or exc.args[0][0] != label:
                            raise
                        print("精确拦截", label)
                    else:
                        raise AssertionError("漏拦 " + label)
                    finally:
                        path.write_text(clean)
            inspect(c, "pass", **data)
            print("全部通过")


if __name__ == "__main__":
    main()
