"""批量重试确认和中断回执。仅创建临时项目，作业列表、断网和所有重试均在浏览器内模拟。"""

import argparse
from contextlib import closing, nullcontext
from pathlib import Path

import generation_batch_scope_browser_check as queue

bc = queue.bc
DETAIL = """
const batchRead=window.fetch;
window.fetch=async(input, options={})=>{
  const url=new URL(input.url||input,location.href);
  if(url.pathname==='/api/jobs' && window.delayQueue) await window.delayQueue;
  if(url.origin===location.origin && url.pathname==='/api/jobs/102' && (options.method||'GET')==='GET'){
    return Response.json({id:102,project_id:2,capability:'video',capability_label:'隔离原单',
        provider_code:'mock',model_code:'mock',kind:'video_local',status_label:'已失败',
        status:'failed',execution_mode:'local',prompt_preview:'隔离样例',retry_count:1,superseded_by_job_id:201});
  }
  return batchRead(input,options);
};
"""
MUTATIONS = {
    "checkbox": (
        "receipt.hidden = false;\n      syncCheckboxes();",
        "receipt.hidden = false;",
        "已发项不保留视觉勾选",
    ),
    "groups": (
        "${batchBreakdown(groups)}\n        <p>若原",
        "\n        <p>若原",
        "确认逐项目列出原单",
    ),
    "submitted": ("else if (unchanged) {", "else if (false) {", "只保留未发项目"),
    "changed": (
        "const unchanged = revision === selectionRevision;",
        "const unchanged = true;",
        "中断不覆盖新选择",
    ),
}


def check(c, token, shots, before):
    for pid in [1, 2, 3]:
        assert (
            bc.api(
                "/api/projects", token, "POST", {"name": "星港 <b>终章</b>" if pid == 2 else "星港"}
            )["id"]
            == pid
        )
    bc.api("/api/context", token, "PUT", {"project_id": 1, "episode_id": None})
    bc.viewport(c, 390, 844)
    c.cmd("Page.navigate", url=bc.BASE + "/#generate")
    js = c.eval
    label = "原版" if before else "新版"

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8) is True, (
            expr,
            js(
                "[sent,blocked,window.__errs,qa('[data-select-job]').map(n=>[n.dataset.selectJob,n.disabled,n.checked]),qa('[data-retry]').map(b=>b.id),q('#gen-drawer-sub')?.innerText,q('#gen-drawer-body')?.innerText.slice(0,120)]"
            ),
        )

    def test(name, expr):
        assert js(expr), name
        print("通过", name, flush=True)

    wait("qa('#gen-rows [data-job]').length===4")
    assert js(queue.SETUP)
    js("q('#gen-batch-toggle').click();pick(101);pick(102);pick(103);start()")
    wait("visible(q('[data-d-ok]'))")
    bc.capture(c, shots, label + "-批量确认")
    if not before:
        test(
            "确认逐项目列出原单",
            """qa('[data-d-body] .gen-batch-groups li').length===3 &&
          ['101','102','103'].every((id,i)=>{const row=qa('[data-d-body] .gen-batch-groups li')[i];
          return row.textContent.includes('#'+(i+1)) && row.textContent.includes('原单 #'+id)}) &&
          q('[data-d-body]').innerText.includes('<b>终章</b>')&&!q('[data-d-body] b b')""",
        )
    js("q('[data-d-cancel]').click()")
    test("取消不写入", "sent.length===0 && batch.selectedJobIds.size===3")
    js("start();accept()")
    wait("pending.length===1")
    js("nextReceipt()")
    wait("pending.length===1")
    js("window.delayQueue=new Promise(r=>window.finishRead=r);pending.shift()(null)")
    wait("!q('#gen-batch-retry-btn').hasAttribute('aria-busy')")
    print("发送与中断后勾选", js("[sent,[...batch.selectedJobIds.keys()]]"))
    if before:
        return
    wait("visible(q('#gen-batch-receipt'))")
    test(
        "只保留未发项目",
        """JSON.stringify(sent)==='[[1,101],[2,102]]' &&
        batch.selectedJobIds.size===1 && batch.selectedJobIds.get(103)===3""",
    )
    test(
        "已发项不保留视觉勾选",
        """qa('[data-select-job]:checked').length===1 &&
        q('[data-select-job]:checked').dataset.selectJob==='103' &&
        qa('#gen-rows .is-selected').length===1 && q('#gen-rows .is-selected').dataset.job==='103'""",
    )
    js("finishRead(); window.delayQueue=null")
    test(
        "中断回执区分三组",
        """['已重投 1 条','请核对原单','尚未发送'].every((s,i)=>
        qa('#gen-batch-receipt li')[i].innerText.includes(s)) &&
        document.documentElement.scrollWidth<=innerWidth""",
    )
    js("q('#gen-batch-receipt').scrollIntoView({block:'center'})")
    bc.capture(c, shots, "新版-断网回执")
    js("window.received=true;q('[data-check-queue]').click()")
    wait("""!q('[data-check-queue]').disabled && q('[data-select-job="102"]').disabled &&
           !q('#gen-row-retry-102') && !!q('#gen-row-retry-103')""")
    js("q('[data-check-job]').click()")
    wait("visible(q('#gen-drawer')) && q('#gen-drawer-title').innerText==='作业 #102'")
    wait("q('#gen-drawer-sub').innerText.includes('隔离原单') && !q('[data-retry=\"102\"]')")
    js("q('#gen-drawer-close').click()")
    test("核对只读取原单", "sent.length===2&&!blocked.length&&!pending.length")
    js("start();accept()")
    wait("pending.length===1")
    test("继续只发第三组", "JSON.stringify(sent)==='[[1,101],[2,102],[3,103]]'")
    js("nextReceipt()")
    wait(
        "!batch.batchSelectMode && !batch.selectedJobIds.size && !visible(q('#gen-batch-receipt'))"
    )
    bc.viewport(c, 1440, 900)
    js("window.received=false;q('#gen-refresh').click()")
    wait("visible(q('#gen-row-retry-102'))")
    js("q('#gen-batch-toggle').click();pick(101);pick(102);start();accept()")
    wait("pending.length===1")
    js("q('#gen-batch-clear-sel').click();pick(101);pending.shift()({retried_count:0})")
    wait("pending.length===1")
    js("pending.shift()({project_id:3,retried_count:1})")
    wait("!q('#gen-batch-retry-btn').hasAttribute('aria-busy')")
    test("中断不覆盖新选择", "batch.selectedJobIds.size===1 && batch.selectedJobIds.has(101)")
    test(
        "错项目回执不报成功",
        """visible(q('#gen-batch-receipt')) &&
        q('#gen-batch-receipt').innerText.includes('跳过 1 条') &&
        q('#gen-batch-receipt').innerText.includes('待核对 1 条') &&
        !blocked.length && !window.__errs.length""",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", type=Path)
    mode.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    source = (
        bc.mutated_frontend("js/views/generate-batch.js", *change[:2])
        if change
        else nullcontext(args.baseline)
    )
    with (
        source as frontend,
        bc.isolated_browser(
            bc.FORM_RECORDER + "window.thirdProject=true;" + queue.RECORDER + DETAIL,
            frontend=frontend,
        ) as (client, session),
        closing(client.s),
    ):
        try:
            check(client, session, args.screenshots, args.baseline)
        except AssertionError as exc:
            if not change or exc.args != (change[-1],):
                raise
            print("精确拦截", change[-1])
        else:
            if change:
                raise AssertionError("漏拦 " + change[-1])
