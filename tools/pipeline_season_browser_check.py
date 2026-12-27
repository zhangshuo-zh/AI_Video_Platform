"""整季排产的真浏览器回归。空库 + 本地纯检查模板，无生成节点，不启动 Worker。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
from generation_desktop_browser_check import STREAM_RECORDER

RECORDER = (
    bc.FORM_RECORDER
    + STREAM_RECORDER
    + """
window.writes=[];
const request=window.fetch;
window.fetch = (input, init={}) => {
  const path = new URL(input.url || input, location.href).pathname;
  if (init.method==='POST') window.writes.push(path);
  return request(input,init);
};
window.searchFor = value=>{
  const f=q('#season-search'); f.value=value; f.dispatchEvent(new Event('input',{bubbles:true}));
};
window.syncBoard=()=>q('[data-season-board]').dispatchEvent(new Event('season-sync'));
"""
)

SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]

MUTATIONS = [
    ("i.status === 'failed' || i.counts?.failed > 0", "false", "启动被拒与可重试集数"),
    (
        "['review', '待审或核对', review]",
        "['review', '待审或核对', pending]",
        "只看待审分集",
    ),
    (
        "const boxes = shown();",
        "const boxes = [...group.querySelectorAll('input')];",
        "搜索内切换保留隐藏集",
    ),
    (
        "const selected = boxes.filter(b => b.checked);",
        "const selected = boxes;",
        "底部统计勾选总量",
    ),
    ("|| revision !== expected", "", "过期同步不回滚暂停"),
    ("if (r.skipped_rejected)", "if (false)", "驳回与未修复原因照实显示"),
]


def seed(token):
    import services
    from repositories.pipeline import pipeline_repo

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    tid = pipeline_repo.ensure_template(
        name="剧本校对与分镜确认",
        version=1,
        builtin=False,
        description="只检查分镜，等待人工签字",
        definition={
            "nodes": [
                {"key": "project", "type": "project_input", "depends_on": []},
                {"key": "episode", "type": "episode_input", "depends_on": ["project"]},
                {"key": "check", "type": "shot_validate", "depends_on": ["episode"]},
                {"key": "gate", "type": "human_gate", "depends_on": ["check"]},
            ]
        },
    )["id"]
    pid = post("/api/projects", name="雾岸来信", tags=[], description="")["id"]
    titles = [
        "渡口",
        "潮汐之间",
        "夜航的信",
        "南风归来",
        "远方的潮声",
        "海上灯火",
        "初雪",
        "归途",
    ]
    episodes = []
    for index, title in enumerate(titles):
        eid = post(f"/api/projects/{pid}/episodes", title=title)["id"]
        episodes.append(eid)
        if index:
            post(
                f"/api/episodes/{eid}/shots",
                summary=title,
                prompt="海边的信箱",
                duration=5,
                asset_ids=[],
            )
        services.create_document(
            pid, eid, "script", f"{title} · 剧本", "海面笼罩着雾气。", "作者"
        )
    path = f"/api/projects/{pid}/seasons"
    old = post(path, template_id=tid, episode_ids=episodes[6:], name="尾声 · 初校")
    bc.api(
        f"/api/seasons/{old['id']}/cancel", token, "POST", {"reason": "调整制作顺序"}
    )
    batch = post(
        path,
        template_id=tid,
        episode_ids=episodes[:6],
        name="第一季 · 分镜联审",
        max_active_runs=2,
    )
    assert [i["status"] for i in batch["items"]] == [
        "failed",
        "waiting_review",
        "waiting_review",
        "pending",
        "pending",
        "pending",
    ], batch
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": episodes[0]})
    return batch, old, episodes


def exercise(c, token, data, index, *, shots=None, before=False, short=False):
    d, old, episodes = data
    js = c.eval
    number = d["id"]
    run_id = d["items"][1]["run_id"]

    def check(name, expression, wait=False):
        ok = (
            bc.wait_for(c, f"Boolean({expression})")
            if wait
            else js(f"Boolean({expression})")
        )
        if ok is not True:
            raise AssertionError(
                (
                    name,
                    js("""[location.hash,window.__errs,window.writes,
              q('#view-root')?.innerText?.slice(0,650),q('#season-modal-err')?.innerText]"""),
                )
            )
        print("通过", name)

    def click(sel):
        js(f"q({json.dumps(sel)}).click()")

    def visit(stamp):
        key = f"?season={index}-{stamp}"
        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + f"/{key}#pipeline/2")
        assert (
            bc.wait_for(
                c,
                f"Boolean(location.search==='{key}' && window.q && visible(q('[data-new-season]')))",
                timeout=8,
            )
            is True
        ), (key, js("[location.hash,window.__errs]"))

    def viewports(modal=False):
        for w, h, theme in SIZES:
            lib.size(c, w, h, theme)
            name = "选集" if modal else "批次"
            if not before:
                if modal:
                    check(
                        f"{w} 选集与提交按钮可见",
                        """q('#season-modal .modal-body').scrollWidth<=q('#season-modal .modal-body').clientWidth+1 &&
                      ['[data-season-ok]','[data-season-cancel-modal]','[data-season-count]'].every(sel=>{
                        const b=q(sel).getBoundingClientRect();
                        return b.width>0 && b.bottom<=innerHeight && b.top>=0 && b.right<=innerWidth+1;
                      })""",
                    )
                else:
                    check(
                        f"{w} 批次与分集无横溢",
                        """document.documentElement.scrollWidth<=innerWidth+1 &&
                      qa('.season-detail,.pl-batch-rows li,.pl-batch-rail button,.pl-batch-actions')
                        .every(el=>el.scrollWidth<=el.clientWidth+1)""",
                    )
            bc.capture(
                c, shots, f"整季-{'改前' if before else '改后'}-{name}-{w}-{theme}"
            )
        lib.size(c, 1440, 900)

    visit("list")
    if before:
        click(f'[data-open-season="{number}"]')
        lib.wait(c, "!!q('.season-detail')")
        viewports()
        click("[data-new-season]")
        viewports(True)
        return

    check("默认打开未收尾批次", f"q('[data-season-id]')?.dataset.seasonId==='{number}'")
    check(
        "启动被拒与可重试集数",
        f"""q('[data-season-episode="{episodes[0]}"] .chip').textContent==='启动被拒' &&
      q('[data-season-retry]')?.innerText.includes('（1）')""",
    )
    check(
        "按节点显示进度",
        f"""q('[data-season-episode="{episodes[1]}"] progress')?.value===75""",
    )
    if not short:
        viewports()
    click("[data-season-filter=review]")
    check(
        "只看待审分集",
        f"""qa('[data-season-episode]').map(e=>Number(e.dataset.seasonEpisode)).join(',')==='{episodes[1]},{episodes[2]}'""",
    )
    click("[data-season-filter=failed]")
    check(
        "失败提示跟随分集",
        f"""qa('[data-season-episode]').length===1 &&
      q('[data-season-episode="{episodes[0]}"]').innerText.includes('没有镜头')""",
    )
    click(f'[data-open-season="{old["id"]}"]')
    check(
        "已取消批次无重试操作",
        """!q('[data-season-retry]') && !q('[data-season-pause]') &&
       q('.season-detail').innerText.includes('调整制作顺序') && q('.season-detail').innerText.includes('不再排产')""",
    )
    click(f'[data-open-season="{number}"]')
    click("[data-new-season]")
    if not short:
        viewports(True)
    js("searchFor('潮')")
    check("搜索同时匹配两集", "qa('#season-eps input').filter(visible).length===2")
    click("[data-season-all]")
    check(
        "搜索内切换保留隐藏集",
        """qa('#season-eps input:checked').length===6 &&
      qa('#season-eps input:checked').every(b=>!visible(b))""",
    )
    check(
        "底部统计勾选总量",
        """q('[data-season-count]').innerText.includes('已选 6 集 · 5 镜') &&
      q('[data-season-count]').innerText.includes('1 集无分镜')""",
    )
    check(
        "隐藏勾选明确提醒",
        "q('[data-season-count]').innerText.includes('含搜索外 6 集')",
    )
    js("searchFor('没有这集')")
    check(
        "无匹配不能误选",
        "q('[data-season-all]').disabled && visible(q('[data-season-none]'))",
    )
    js("searchFor('')")
    click("[data-season-all]")
    click("[data-season-all]")
    js("searchFor('潮')")
    click("[data-season-ok]")
    check(
        "空选择清搜索并定位",
        "q('#season-search').value==='' && q('#season-eps input').ariaInvalid==='true' && !writes.length",
    )
    click("[data-season-all]")
    check(
        "批量选择修正错误",
        "q('#season-modal-err').hidden && !q('#season-eps input').ariaInvalid",
    )
    click("[data-season-cancel-modal]")
    visit("sync")
    js(f"""(async()=>{{
        const {{api}}=await import('/js/api.js');
        const batch={json.dumps(d)}, oldList=[batch,{json.dumps(old)}];
        window.pauses=0;
        api.seasons=async()=>new Promise(r=>window.readOld=()=>r(oldList));
        api.pauseSeason=async()=>{{pauses++;return new Promise(r=>window.paused=()=>r({{...batch,paused:true,status:'paused',status_label:'已暂停'}}))}};
        api.retrySeasonFailed=async()=>({{...batch,retry:{{nodes:0,cleared_items:0,started_runs:0,skipped_rejected:1,problems:['作业仍在运行']}}}});
        syncBoard();
    }})()""")
    check("挂起同步请求", "typeof readOld==='function'", True)
    js("const btn=q('[data-season-pause]'); btn.click();btn.click();")
    check("连点只发一次暂停", "pauses===1 && q('[data-season-pause]').disabled")
    js("paused()")
    check("先收到暂停回执", "visible(q('[data-season-resume]'))", True)
    js("readOld();new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
    check("过期同步不回滚暂停", "visible(q('[data-season-resume]'))")
    click("[data-season-retry]")
    check(
        "确认前标明批次和保留范围",
        "q('[data-d-body]').innerText.includes('分镜联审') && q('[data-d-body]').innerText.includes('保留成功镜头')",
    )
    click("[data-d-ok]")
    check(
        "驳回与未修复原因照实显示",
        """q('[data-season-message]').innerText.includes('跳过 1 个审核驳回节点') &&
      q('[data-season-message]').innerText.includes('作业仍在运行') && q('[data-season-message]').innerText.includes('仍有失败项')""",
        True,
    )
    if short:
        return

    visit("partial")
    js("""(async()=>{
      const {api}=await import('/js/api.js'),{renderView}=await import('/js/router.js');
      const original=api.pipelineTemplates;
      api.pipelineTemplates=async()=>{throw Error('模板暂不可用')};
      try{ await renderView('pipeline',{sub:2}); }finally{ api.pipelineTemplates=original; }
    })()""")
    check(
        "模板失败时仍能操作已有批次",
        """q('.pl-batch .empty.err').innerText.includes('模板暂不可用') &&
      !q('[data-new-season]') && visible(q('[data-season-pause]')) && visible(q('[data-season-retry]'))""",
    )
    click(".pl-batch .empty.err [data-retry]")
    check(
        "重读模板恢复新建入口",
        "visible(q('[data-new-season]')) && !q('.pl-batch .empty.err')",
        True,
    )

    visit("tasks")
    check(
        "整季已连接单路推送",
        "queueStreams.length===1 && queueStreams[0].readyState===EventSource.OPEN",
        True,
    )
    js("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
    check("离开整季文档释放推送", "queueClosed()")
    js(
        """for(let i=0;i<2;i++) dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))"""
    )
    check(
        "整季文档恢复只重连一次",
        """
      queueStreams.length===2 && queueStreams[0].url===queueStreams[1].url &&
      queueStreams[1].readyState===EventSource.OPEN && q('#pl-sse-badge').classList.contains('on')""",
        True,
    )
    js("queueStreams[0].dispatchEvent(new Event('error'))")
    check("过期流不能更改新连接状态", "q('#pl-sse-badge').classList.contains('on')")
    click(f'[data-batch-tasks="{episodes[0]}"]')
    check(
        "未建运行也能直达本集待办",
        "location.hash==='#production/tasks' && q('[data-lead]')?.innerText.includes('建立分镜')",
        True,
    )
    js("(async()=>{window.pageStore=(await import('/js/store.js')).store})()")
    check(
        "生产工作台保持目标集与项目",
        f"pageStore.currentEpisodeId==={episodes[0]} && pageStore.currentId==={d['project_id']}",
    )
    check("路由切离整季释放推送", "queueClosed()")
    visit("actions")
    click("[data-season-pause]")
    check("真实暂停", "visible(q('[data-season-resume]'))", True)
    assert bc.api(f"/api/seasons/{number}", token)["paused"]
    click("[data-season-resume]")
    check("真实恢复", "visible(q('[data-season-pause]'))", True)
    assert not bc.api(f"/api/seasons/{number}", token)["paused"]
    click("[data-season-cancel]")
    click("[data-d-cancel]")
    check("取消确认不发请求", "!writes.some(s=>s.endsWith('/cancel'))")
    click("[data-season-retry]")
    click("[data-d-ok]")
    check(
        "真实重排后仍拦截无分镜集或等待空位",
        """q('[data-season-message]').innerText.includes('清除 1 集启动错误') &&
      q('[data-season-message]').innerText.includes('新建 0 条运行')""",
        True,
    )
    after = bc.api(f"/api/seasons/{number}", token)
    assert [i["run_id"] for i in after["items"]] == [i["run_id"] for i in d["items"]]
    assert after["items"][0]["status"] == "pending"
    print("通过 真实重排未覆盖已启动运行")
    click(f'[data-open-run="{run_id}"]')
    check(
        "整季跨集进入精确单集",
        f"""q('[data-pl-to=season]')?.innerText.includes('#{number}') &&
      q('[data-open-run="{run_id}"]')?.ariaPressed==='true'""",
        True,
    )
    click("[data-pl-to=season]")
    check("回到原批次", f"q('[data-season-id]')?.dataset.seasonId==='{number}'", True)
    click("[data-new-season]")
    click("[data-season-all]")
    js(f"""q('#season-tpl').value='{d["template_id"]}';q('#season-name').value='回声 · 补校';
        for (const i of {json.dumps(episodes[6:])}) q('#season-eps input[value="'+i+'"]').click();
        searchFor('归途');""")
    click("[data-season-ok]")
    check(
        "保留隐藏选择且准确打开新批次",
        """q('.season-detail h2').innerText.includes('回声 · 补校') &&
      qa('[data-season-episode]').length===2""",
        True,
    )
    latest = bc.api(f"/api/projects/{d['project_id']}/seasons", token)[0]
    assert [i["episode_id"] for i in latest["items"]] == episodes[6:]
    print("通过 实际提交的分集按集序排列")
    click("[data-season-cancel]")
    click("[data-d-ok]")
    check(
        "真实取消不再显示可操作入口",
        """q('.season-detail h2').innerText.includes('已取消') &&
      !q('[data-season-cancel]') && !q('[data-season-retry]')""",
        True,
    )
    js("""(async()=>{
        const {store}=await import('/js/store.js'),{renderView}=await import('/js/router.js');
        const can=store.can.bind(store);store.can=code=>code!=='job:submit' && can(code);
        await renderView('pipeline',{sub:2});
    })()""")
    click(f'[data-open-season="{number}"]')
    check(
        "只读账号可以查阅、不能发起或改批次",
        """!q('#season-modal') && !q('[data-new-season]') && !q('[data-season-pause]') &&
      !!q('[data-open-run]') && !!q('[data-season-monitor]')""",
    )
    check("无前端异常", "!window.__errs.length")
    from db import get_conn

    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 0
    print("通过 未创建任何生成作业")


def run(args, front):
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_PILOT_DESKTOP_PREPARATION="1"
    )
    with bc.isolated_browser(RECORDER, frontend=front) as (c, token), closing(c.s):
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        fixture = seed(token)
        if args.mutations:
            path = front / "js/workspace/pipeline-season.js"
            original = path.read_text()
            for index, (snippet, change, expected) in enumerate(MUTATIONS):
                assert original.count(snippet) == 1, snippet
                path.write_text(original.replace(snippet, change))
                try:
                    exercise(c, token, fixture, index, short=True)
                except AssertionError as e:
                    if e.args[0][0] != expected:
                        raise
                    print("精确拦截", expected)
                else:
                    raise AssertionError("未拦截 " + expected)
                finally:
                    path.write_text(original)
        exercise(c, token, fixture, "final", shots=args.shots, before=bool(args.before))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("禁止跳过断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.mutations:
        with tempfile.TemporaryDirectory(prefix="fv-season-") as temp:
            run(args, shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "frontend"))
    else:
        run(args, args.before)
