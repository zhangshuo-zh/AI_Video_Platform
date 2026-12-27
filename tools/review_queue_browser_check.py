"""审核中心回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import os
import shutil
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.sent=[]; window.hold='';window.offline='';
const monitor=window.fetch.bind(window);
window.fetch=async(input,opt={})=>{
const path=new URL(input.url||input,location.href).pathname;
if((opt.method||'GET')!=='GET') sent.push([path,opt.body]);
if(hold===path)await new Promise(r=>window.resume=r);
if(offline===path)return new Response('{}',{status:503});
return monitor(input,opt)};
"""
)


def seed(token, samples):
    import desktop_workspace_browser_check as cinema
    import services
    from repositories.jobs import jobs
    import jobfiles
    from repositories.reviews import reviews

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, _ = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )

    uid = bc.mc._admin_id()
    for jid, decision in [(1, "approved"), (2, "returned")]:
        reviews.upsert_sign(
            project_id=pid,
            target_kind=reviews.JOB,
            target_id=jid,
            gate_id=None,
            base_version=services.artifact_version(jobs.get(jid)),
            anchor="artifact",
            decision=decision,
            note="ok",
            user_id=uid,
        )
    kind = "video"
    sid = 4
    jid = jobs.create(
        {
            "project_id": pid,
            "episode_id": eid,
            "shot_id": sid,
            "capability": kind,
            "kind": "video_local" if kind == "video" else kind,
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "mock-1",
            "adapter_version": "mock",
            "prompt_snapshot": "两件",
            "params": {},
            "input_refs": [],
            "created_by": uid,
        }
    )["id"]
    assert jobs.claim_next("binding", 60)["id"] == jid
    _, folder = jobfiles.ensure_dirs(jid)
    paths = []
    assert jid == 7
    for original in (3, 4):
        path = folder / f"take-{original}.mp4"
        shutil.copyfile(jobfiles.ensure_dirs(original)[1] / f"{original}.mp4", path)
        paths.append(jobfiles.relative(path))
    jobs.succeed(jid, "binding", "", paths, 10)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})


def exercise(frontend=None, old=False, shots=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),qa('dialog[open],.modal:not([hidden]),.toast,.toast-wrap,[role=alert]').filter(visible).map(e=>e.innerText.slice(0,200)),q('#view-root')?.innerText.slice(0,140),q('[data-issue-screen] video')?.currentTime]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, val, event="change"):
            js(
                f"(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(val))};s.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
            )

        def snap(name):
            bc.capture(
                c,
                shots,
                ("改前" if old else "改后") + "-" + str(name),
                delay=1100 if name == 1440 else 380,
            )

        bc.viewport(c, 1440, 900)

        c.cmd("Page.navigate", url=bc.BASE + "/#review/1")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        test("项目队列", "qa('[data-pick]').length===7")
        if shots:
            snap("队列")
        click('[data-open-job="4"]')
        test("放映就绪", "q('[data-issue-screen] video')?.readyState>=2")
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            lib.size(c, w, h, theme)
            js("q('#job-review-detail').scrollIntoView({block:'start'})")
            if shots:
                snap(w)
            if not old:
                test(f"{w} 不横溢", "document.documentElement.scrollWidth<=innerWidth+1")
        if old:
            return
        lib.size(c, 1440, 900)
        test(
            "自动检查通过项可见",
            "['媒体读得出来','产物文件在盘上'].every(t=>q('#job-review-detail').innerText.includes(t))",
        )

        def pick_job(jid):
            js("window.was=q('#job-review-detail')")
            click(f'[data-open-job="{jid}"]')
            test(
                f"选中 {jid}",
                f"!was?.isConnected && q('tr.sel')?.dataset.rqId==='{jid}' && !!q('#job-review-detail [data-rq-job]')",
            )

        def file(index):
            setval("[data-review-file]", index)
            test(
                f"选择第 {index + 1} 件",
                f"q('[data-issue-screen] video')?.src.endsWith('/artifacts/{index}') && q('[data-issue-screen] video').readyState>=2",
            )

        click("[data-rq-back]")
        test("回队列可直接搜索", "document.activeElement===q('[data-rv-search]')")
        setval("[data-rv-search]", "第 04 镜", "input")
        test(
            "同镜筛选",
            "q('[data-rv-count]').textContent==='2 / 7' && visible(q('[data-pick=\"7\"]'))",
        )
        click("[data-rq-episode]")
        setval("[data-rq-type]", "image")
        test("无匹配禁用开始待审", "visible(q('[data-rv-empty]')) && q('[data-rq-start]').disabled")
        click("[data-rq-reset]")
        click('[data-rv-filter="4"]')
        test(
            "退回和驳回",
            "q('[data-rv-count]').textContent==='1 / 7' && visible(q('[data-pick=\"2\"]'))",
        )
        click("[data-rq-reset]")
        setval("#job-review-note", "单条意见", "input")
        click('[data-rq-move="1"]')
        test(
            "前后条不串备注", "q('tr.sel')?.dataset.rqId==='3' && q('#job-review-note')?.value===''"
        )
        click('[data-rq-move="-1"]')
        test(
            "按作业恢复备注",
            "q('tr.sel')?.dataset.rqId==='4' && q('#job-review-note')?.value==='单条意见'",
        )
        click('[data-pick="4"]')
        test("勾选", "visible(q('#batch-review-note')) && visible(q('#job-review-note'))")
        setval("[data-rv-search]", "#7", "input")
        test(
            "筛选保留勾选",
            "visible(q('[data-rv-pinned]')) && visible(q('[data-pick=\"4\"]')) && qa('tr[data-rq-id]:not([hidden])').length===2",
        )
        test(
            "批签处明确筛选外原单",
            """visible(q('[data-rq-scope]')) && q('[data-rq-scope]').innerText.includes('筛选外 1 条（#4）')
            && !q('[data-rq-scope]').innerText.includes('#7') && q('[data-pick="4"]').checked""",
        )
        if shots:
            js("q('[data-rq-scope]').scrollIntoView({block:'center'})")
            snap("跨筛选批签")
        click("[data-rv-pinned]")
        test("定位保留项不签字不改勾选", """document.activeElement.dataset.pick==='4'
             && document.activeElement.checked && q('[data-rv-search]').value==='#7'
             && !sent.some(x=>String(x).includes('batch'))""")
        setval("[data-rv-search]", "#4", "input")
        test("回到匹配集清除提醒", "q('[data-rq-scope]').hidden")
        setval("[data-rv-search]", "#7", "input")
        click("[data-batch=clear]")
        test(
            "清空后撤销置顶",
            "!q('[data-batch]') && !visible(q('[data-pick=\"4\"]')) && visible(q('[data-rq-reset]'))",
        )
        click("[data-rq-reset]")
        pick_job(7)
        test("多件不自动播放", "!q('[data-issue-screen] video') && !!q('[data-review-file]')")
        file(1)
        setval("#job-whole-note", "整单意见", "input")
        setval("#job-review-note", "第二件", "input")
        file(0)
        test(
            "切件保留整单备注",
            "q('#job-whole-note')?.value==='整单意见' && q('#job-review-note')?.value===''",
        )
        setval("#job-review-note", "第一件", "input")
        file(1)
        test("分件恢复备注", "q('#job-review-note')?.value==='第二件'")
        player = "q('#job-review-detail [data-issue-screen] video')"
        js(player + ".currentTime=0.36")
        test("定位播放头", player + ".currentTime>0.35 && !" + player + ".seeking")
        if shots:
            snap("第二件")
        click("[data-rq-shot]")
        test(
            "工作台接收原件",
            "q('#sw-review-target video')?.src.endsWith('/artifacts/1') && Math.abs(q('#sw-review-target video').currentTime-.36)<.05",
        )
        js("q('#sw-review-target video').currentTime=.55")
        test("工作台调整时间", "!q('#sw-review-target video').seeking")
        click("#sw-back")
        test(
            "工作台原件原帧回看",
            player
            + "?.src.endsWith('/artifacts/1') && Math.abs("
            + player
            + ".currentTime-.55)<.05 && q('#job-review-note')?.value==='第二件'",
        )
        click("[data-rq-job]")
        test(
            "生成中心打开匹配作业",
            "q('#gen-drawer-title')?.textContent==='作业 #7' && q('[data-gen-review]')?.textContent==='返回审核'",
        )
        if shots:
            snap("生成任务")
        click("[data-gen-review]")
        test(
            "生成中心返回原件",
            player
            + "?.src.endsWith('/artifacts/1') && Math.abs("
            + player
            + ".currentTime-.55)<.05 && q('#job-whole-note')?.value==='整单意见'",
        )
        js("window.offline='/api/jobs/7/review-sign';sent=[]")
        decline = '[data-jsign=returned][data-anchor="artifact:1"]'
        click(decline)
        test(
            "网络失败保留草稿",
            "sent.length===1 && q('#job-review-note')?.value==='第二件' && visible(q('[data-jsign=returned]'))",
        )
        js("window.offline='';window.hold='/api/jobs/7/review-sign';sent=[]")
        click(decline)
        test(
            "签字只送当前件",
            "!!window.resume && JSON.parse(sent[0][1]).note==='第二件' && JSON.parse(sent[0][1]).anchor==='artifact:1'",
        )
        click('[data-pick="4"]')
        click("[data-rq-job]")
        click("[data-jsign=returned][data-anchor=artifact]")
        js("new Promise(r=>setTimeout(r,180))")
        test(
            "签字在途拦截重复和跳转",
            "sent.length===1 && !q('[data-batch]') && !!q('#job-whole-note') && location.hash==='#review/1/a7'",
        )
        js("hold='';resume();window.resume=null")
        test(
            "签字完成保留整条", "!q('#job-review-note') && q('#job-whole-note')?.value==='整单意见'"
        )
        file(1)
        test(
            "签字只清本件",
            "q('#job-review-note')?.value==='' && q('#job-whole-note')?.value==='整单意见'",
        )
        file(0)
        test("未签件草稿保留", "q('#job-review-note')?.value==='第一件'")
        pick_job(4)
        test("恢复原单意见", "q('#job-review-note')?.value==='单条意见'")
        import jobfiles
        from repositories.jobs import jobs

        path = jobfiles.artifact_at(jobs.get(4)["result_paths_json"], 0)
        raw = path.read_bytes()
        path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        pick_job(5)
        pick_job(4)
        test("文件同大小变化隔离备注", "q('#job-review-note')?.value===''")
        click('[data-pick="4"]')
        test("批量等待签字", "visible(q('[data-batch=rejected]')) && !!q('[data-rq-job]')")
        js("sent=[];window.resume=null;hold=offline='/api/jobs/review-batch'")
        click("[data-batch=rejected]")
        test("批量在途", "!!window.resume && q('[data-batch=rejected]').disabled")
        js("""(async()=>{const {store}=await import('/js/store.js');
          store.permissions=store.permissions.filter(p=>p!=='review:sign');
          window.was=q('#job-review-detail');hold='';resume()})()""")
        test("权限变化后释放批量锁", "!q('[data-batch=rejected]').disabled && sent.length===1")
        js("offline=''")
        click('[data-open-job="7"]')
        test(
            "只读可核对无写入入口",
            "!was.isConnected && !!q('[data-review-file]') && !q('[data-jsign],[data-pick],#job-review-note')",
        )
        setval("[data-review-file]", 1)
        test(
            "只读切换原始件号",
            player
            + "?.src.endsWith('/artifacts/1') && "
            + player
            + ".readyState>=2 && !q('[data-jsign]')",
        )
        test("无生成请求和脚本异常", "!calls.includes('/api/jobs') && !window.__errs.length")


MUTATIONS = [
    ("js/workspace/review-desk.js", "summary.hidden = !keep.length;", "summary.hidden = true;", "批签处明确筛选外原单"),
    (
        "js/views/review.js",
        "if (project?.id !== pickedProject) selectedFile = null;",
        "if (project?.id !== pickedProject || !store.can('review:sign')) selectedFile = null;",
        "只读切换原始件号",
    ),
    (
        "js/workspace/review-desk.js",
        "new Set([...keep,...visible].map",
        "new Set([...visible].map",
        "筛选保留勾选",
    ),
    (
        "js/views/review.js",
        "fileNotes.get(noteKey(anchor))",
        "anchor==='artifact' ? '' : fileNotes.get(noteKey(anchor))",
        "按作业恢复备注",
    ),
    (
        "js/views/review.js",
        "field.dataset.itemNote || (target.multi",
        "field.id==='job-whole-note' ? 'wrong' : field.dataset.itemNote || (target.multi",
        "切件保留整单备注",
    ),
    (
        "js/views/shot-workbench.js",
        "time:reviewVideo.currentTime}} : returnContext",
        "time:0}} : returnContext",
        "工作台原件原帧回看",
    ),
    (
        "js/views/review.js",
        "${rev.project_id}.${rev.job_id}.${rev.base_version}.${anchor}",
        "${rev.project_id}.${rev.job_id}.${anchor}",
        "文件同大小变化隔离备注",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        file, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(file, src, bad) as front:
            try:
                exercise(front)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots)
