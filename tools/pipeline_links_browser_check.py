"""产线与分集待办、生成中心、运行监控真实浏览器往返。仅写隔离库历史，不启动 Worker。"""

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
window.notices=[];
addEventListener('app:toast',e=>notices.push(e.detail.text));
const fetchLinks=window.fetch;
window.fetch=async(input, opts={})=>{
 const url=new URL(input.url||input,location.href);
 if(window.pauseAt===url.pathname) await new Promise(resolve=>window.releaseLink=resolve);
 return fetchLinks(input,opts);
};
"""
)


def seed(token):
    from db import get_conn, transaction
    from repositories.jobs import jobs
    from repositories.pipeline import pipeline_repo as runs

    admin = bc.mc._admin_id()
    pid = bc.api(
        "/api/projects", token, "POST", {"name": "潮汐异动", "art_style": "2d"}
    )["id"]
    template = next(
        t
        for t in bc.api("/api/pipeline/templates", token)
        if t["name"] == "标准漫剧单集生产"
    )
    eids = [
        bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": title})["id"]
        for title in ("海岸的铜铃", "夜航灯塔", "未排产的外传")
    ]
    shots = [
        bc.api(
            f"/api/episodes/{eids[0]}/shots",
            token,
            "POST",
            {"summary": name, "prompt": name, "duration": 4, "asset_ids": []},
        )["id"]
        for name in ("镜头推近船舷", "微光照亮铃铛")
    ]

    def history(eid):
        rid = runs.create_run(
            project_id=pid,
            episode_id=eid,
            template_id=template["id"],
            template_version=template["version"],
            input_snapshot={"shots": [{"id": sid} for sid in shots]}
            if eid == eids[0]
            else {},
            idempotency_key=None,
            created_by=admin,
            started_at="2026-12-24 09:35:05",
        )["id"]
        nodes = (
            [
                {
                    "node_key": f"image#s{sid}",
                    "node_type": "image_generate",
                    "label": f"关键帧生成 · 镜 {i}",
                    "depends_on": [],
                    "input": {"shot_id": sid, "shot_seq": i},
                }
                for i, sid in enumerate(shots, 1)
            ]
            if eid == eids[0]
            else [
                {
                    "node_key": "read",
                    "node_type": "episode_input",
                    "label": "读分集",
                    "depends_on": [],
                }
            ]
        )
        runs.create_nodes(rid, nodes)
        for n in runs.nodes_for_run(rid):
            assert runs.try_begin(n["id"])
            assert runs.finish_node(
                n["id"],
                "failed",
                error_code="ADAPTER_ERROR",
                error_message="设备不可用，请检查运行监控",
            )
        return rid

    old = history(eids[0])
    runs.finish(old)
    # 单集列表仅含最近 100 条。第一条历史运行必须经指定编号单独读取。
    with transaction():
        for _ in range(98):
            runs.finish(history(eids[1]))
    main = history(eids[0])
    other = history(eids[1])
    recent = bc.api(f"/api/projects/{pid}/pipeline/runs", token)
    assert len(recent) == 100 and old not in {row["id"] for row in recent}
    key = f"image#s{shots[1]}"

    def record(rid, valid=True, linked=True):
        refs = (
            [{"pipeline_run_id": rid, "node_key": key, "node_type": "image_generate"}]
            if linked
            else []
        )
        jid = jobs.create(
            {
                "project_id": pid,
                "episode_id": eids[0],
                "shot_id": shots[1],
                "capability": "image",
                "kind": "image",
                "execution_mode": "local",
                "provider_code": "mock",
                "model_code": "mock-1",
                "created_by": admin,
                "input_refs": refs,
                "prompt_snapshot": "微光照亮铃铛",
            }
        )["id"]
        # 只还原历史作业与节点关系；不测入队、派发或执行。
        with get_conn() as conn:
            conn.execute(
                "UPDATE job SET status='failed',error_code='ADAPTER_ERROR',error_message='设备不可用',finished_at=datetime('now','localtime') WHERE id=?",
                (jid,),
            )
        if valid:
            runs.attach_job(runs.node_by_key(rid, key)["id"], jid)
        return jid

    original = record(old)
    later = record(old)
    runs.add_event(
        old,
        runs.node_by_key(old, key)["id"],
        "node_retried",
        {"old_job_id": original, "new_job_id": later, "retry_count": 1},
    )
    return {
        "pid": pid,
        "eids": eids,
        "old": old,
        "main": main,
        "other": other,
        "key": key,
        "original": original,
        "later": later,
        "job": record(main),
        "fake": record(old, False),
        "plain": record(main, False, False),
    }


def inspect(c, token, d, folder, case="ok", classic=False):
    js = c.eval
    pid = d["pid"]
    first, second, empty = d["eids"]
    main, key, old, job = d["main"], d["key"], d["old"], d["job"]
    bc.api(
        "/api/context",
        token,
        "PUT",
        {"project_id": pid, "episode_id": first if classic else second},
    )
    c.cmd("Page.navigate", url=bc.BASE + f"/?links={case}#production")
    lib.wait(
        c,
        f"location.search==='?links={case}' && window.q && !!q('#view-root .page-head')",
    )

    def test(label, predicate):
        if (
            bc.wait_for(c, "Boolean(" + predicate + ")", 8 if case == "ok" else 3)
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js(
                        "[location.hash,window.__errs,notices,q('#view-root')?.innerText.slice(0,450),document.activeElement?.outerHTML.slice(0,120)]"
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(selector):
        js(f"q({json.dumps(selector)}).click()")

    def navigate(view, **args):
        js(f"{lib.NAVIGATE}({json.dumps(view)},{json.dumps(args)})")

    def shot(title):
        bc.capture(c, folder, ("列表-" if classic else "") + title)

    def linked(rid):
        return f"q('#pl-detail h2')?.textContent.match(/#([0-9]+)/)?.[1]==='{rid}' && visible(q('[data-pl-to=production]'))"

    def node(rid):
        return (
            linked(rid)
            + f""" && document.activeElement?.dataset.plKey==='{key}' &&
            (q('[data-current-node]')?.dataset.currentNode==='{key}' || !q('[data-current-node]'))"""
        )

    def drawer(jid):
        navigate("generate", sub=0, param=jid)
        test(
            f"独立查看作业 #{jid}",
            f"q('#gen-drawer-title')?.textContent==='作业 #{jid}' && visible(q('[data-task-area=summary]'))",
        )

    def compact(scene):
        for w, h, theme in [
            (390, 844, "night"),
            (320, 568, "day"),
            (820, 1180, "night"),
            (1440, 900, "day"),
        ]:
            lib.size(c, w, h, theme)
            test(
                f"{w} {scene} 链接在屏内",
                """(()=>{const links=qa('[data-pl-to],[data-return-pipeline],[data-project-pipeline],#pb-pipeline,[data-run-link=back]').filter(visible);
             return links.length && document.documentElement.scrollWidth<=innerWidth &&
             links.every(el=>{let r=el.getBoundingClientRect();return r.width>0&&r.left>=-1&&r.right<=innerWidth+1&&
               (innerWidth>860||r.height>=40)})})()""",
            )
            if w in (390, 1440):
                shot(scene + str(w))

    if classic:
        test("列表工作台入口", "visible(q('#pb-pipeline'))")
        click("#pb-pipeline")
    else:
        test("项目总览逐集入口", f"""visible(q('[data-project-pipeline="{first}"]'))""")
        if case == "ok":
            compact("项目总览")
        click(f'[data-project-pipeline="{first}"]')
    test("分集优先本集未结束运行", linked(main))
    test("上下文写回分集", "q('#pl-detail h2').textContent.includes('海岸的铜铃')")
    assert bc.api("/api/context", token)["episode_id"] == first
    if case == "ok":
        compact("运行")
    if not classic:
        js(f"""(()=>{{const field=q('[data-run-query]');field.value='#{main}';
            field.dispatchEvent(new Event('input',{{bubbles:true}}));}})()""")
        test(
            "按运行号筛选当前集",
            f"""qa('[data-open-run]').filter(visible).length===1 &&
          visible(q('[data-open-run="{main}"]'))""",
        )
    if js("!!q('[data-current-node]')"):
        click(f'[data-graph-key="{key}"]')
    log = f'[data-pl-key="{key}"] [data-go-generate="{job}"][data-pl-log]'
    test("第二镜日志入口", f"visible(q({json.dumps(log)}))")
    click(log)
    test(
        "生成中心直达本作业日志",
        f"""q('#gen-drawer-title')?.textContent==='作业 #{job}' && visible(q('[data-task-jump=log][aria-current=location]'))""",
    )
    test("日志返回按钮", f"""visible(q('[data-return-pipeline="{main}"]'))""")
    if case == "ok":
        compact("执行日志")
    click("[data-return-pipeline]")
    test("日志回到第二镜", node(main))
    if not classic:
        test("原路返回保留搜索", f"q('[data-run-query]').value==='#{main}'")
    click("[data-pl-to=production]")
    test(
        "本集制作待办保留返回目标",
        f"""q('#pb-pipeline')?.textContent==='返回产线 #{main}' && visible(q('#pb-pipeline'))""",
    )
    if case == "ok":
        compact("制作待办")
    click("#pb-pipeline")
    test("待办回到原节点", node(main))
    click("[data-pl-to=monitor]")
    test(
        "运行监控保留返回目标",
        f"""q('[data-run-link=back]')?.textContent==='返回产线 #{main}' && visible(q('.run-workers'))""",
    )
    if case == "ok":
        compact("运行监控")
    click("[data-run-link=back]")
    test("监控回到原节点", node(main))
    drawer(d["later"])
    test(
        "历史作业可溯源",
        f"""q('[data-return-pipeline="{old}"]')?.textContent==='定位产线 #{old}'""",
    )
    click("[data-return-pipeline]")
    test("回到指定历史运行而非本集新运行", node(old))
    if not classic:
        test(
            "跨运行定位清除旧筛选",
            f"""!q('[data-run-query]').value &&
            visible(q('[data-open-run="{old}"][aria-pressed=true]'))""",
        )
    drawer(d["original"])
    click("[data-return-pipeline]")
    test("重试前作业也能回到该节点", node(old))
    drawer(d["plain"])
    test("无引用的作业不显示来源", "!q('[data-return-pipeline]')")
    drawer(d["fake"])
    click("[data-return-pipeline]")
    test(
        "拒绝伪造的作业绑定",
        "visible(q('#gen-drawer')) && notices.some(text=>text.includes('不匹配'))",
    )
    drawer(job)
    js(f"window.pauseAt='/api/pipeline/runs/{main}';window.releaseLink=null")
    click("[data-return-pipeline]")
    test(
        "核对作业归属中",
        "!!window.releaseLink && q('[data-return-pipeline][aria-busy=true]')?.disabled",
    )
    navigate("monitor")
    js("window.pauseAt='';window.releaseLink(); new Promise(r=>setTimeout(r,180))")
    test(
        "迟到的归属响应不会抢导航",
        "visible(q('[data-run-link=pipeline]')) && document.body.dataset.view==='monitor'",
    )
    click("[data-run-link=pipeline]")
    test("监控独立进入项目产线", "visible(q('[data-open-run]'))")
    if not classic:
        navigate("production")
        click(f'[data-project-pipeline="{empty}"]')
        test(
            "未排产分集不自动打开其他集",
            "q('#view-root').innerText.includes('没有本集') && !q('#pl-detail')",
        )
        click(f'[data-open-run="{d["other"]}"]')
        test(
            "手动点选解除未命中提示",
            linked(d["other"]) + " && !q('#view-root').innerText.includes('没有本集')",
        )
        click("[data-pl-to=production]")
        test(
            "跨集打开对应待办",
            f"q('#pb-pipeline')?.textContent==='返回产线 #{d['other']}'",
        )
        assert bc.api("/api/context", token)["episode_id"] == second
    if case == "ok":
        # 撤下前端权限以核验显示边界。接口权限由服务端回归单独覆盖。
        js("""(async()=>{const {store}=await import('/js/store.js');
            store.permissions=store.permissions.filter(p=>p!=='job:read')})()""")
        navigate("production")
        test(
            "无作业读取权限隐藏产线入口",
            "visible(q('#pb-refine')||q('[data-open-tasks]')) && !q('#pb-pipeline,[data-project-pipeline]')",
        )
        navigate("monitor")
        test(
            "无作业读取权限隐藏监控联动",
            "visible(q('.run-workers')) && !q('[data-run-link=pipeline]')",
        )
    test(
        "没有发起或重试生产",
        "!calls.some(path=>/pipeline|submit|retry|jobs/.test(path))",
    )
    test("无脚本异常", "!window.__errs?.length")


MUTATIONS = [
    ("current(row) && current(ref)", "current(ref)", "分集优先本集未结束运行"),
    ("node_key:nodeKey", "node_key:undefined", "日志回到第二镜"),
    ("back?.id || hint.pipeline_run_id", "9999", "日志返回按钮"),
    ("if (!ref.returning ||", "if (true ||", "原路返回保留搜索"),
    ("r.id === ref.id", "true", "回到指定历史运行而非本集新运行"),
    ("e.payload?.old_job_id === id", "false", "重试前作业也能回到该节点"),
    ("n.job_id === id ||", "true ||", "拒绝伪造的作业绑定"),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--classic", action="store_true")
    p.add_argument("--screenshots", type=Path)
    args = p.parse_args()
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if args.classic else "1")
    with tempfile.TemporaryDirectory() as tmp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "front")
            if args.mutations
            else None
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            bc.viewport(c, 1440, 900)
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            d = seed(token)
            if args.mutations:
                path = (front / "js/workspace/pipeline-links.js").resolve(strict=True)
                assert path.is_relative_to(front.resolve())
                clean = path.read_text()
                for index, (source, change, label) in enumerate(MUTATIONS):
                    assert clean.count(source) == 1, source
                    path.write_text(clean.replace(source, change))
                    try:
                        inspect(c, token, d, None, f"bad{index}")
                    except AssertionError as exc:
                        if not exc.args or exc.args[0][0] != label:
                            raise
                        print("精确拦截", label, flush=True)
                    else:
                        raise AssertionError("漏拦 " + label)
                    finally:
                        path.write_text(clean)
                        c.eval("sessionStorage.clear()")
                print("恢复正向检查", flush=True)
            inspect(c, token, d, args.screenshots, classic=args.classic)


if __name__ == "__main__":
    main()
