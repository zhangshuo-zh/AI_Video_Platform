"""同一镜的预检补救和多件作业往返。只用临时库，不提交作业。"""
import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
from workbench_compare_browser_check import RECORD, seed

PROBE = RECORD + r"""
const originalFetch=window.fetch;
window.fresh=crypto.randomUUID();
window.breakShot=false;
window.fetch=async (resource,options)=>{
  const url=new URL(resource.url||resource,location.href), path=url.pathname;
  if (path.endsWith('/jobs/3/review')) {
    window.reviewReads=(window.reviewReads||0)+1;
    if (window.reviewOffline) return new Response('{}',{status:503});
  }
  if (sessionStorage.getItem('olderJob') && path.endsWith('/workbench')) {
    const res=await originalFetch(resource,options);
    if (!res.ok || !path.includes('/shots/')) return res;
    if (url.searchParams.get('job_id')==='3') { window.readOlder=true; return res; }
    const body=await res.json();
    body.keyframes.jobs=body.keyframes.jobs.filter(j=>j.job_id!==3);
    return new Response(JSON.stringify(body),{headers:{'Content-Type':'application/json'}});
  }
  if (window.breakShot && /\/shots\/\d+\/workbench$/.test(path)) {
    window.blocked=true;
    return new Response('{"detail":"隔离测试读取失败"}',{status:503,headers:{'Content-Type':'application/json'}});
  }
  return originalFetch(resource,options);
};
window.problem=()=>qa('#cp-modal [data-goto]').find(btn=>JSON.parse(btn.dataset.goto).shot_id);
window.selectedImg=()=>q('[data-job-inspector] .ac-media img')?.getAttribute('src') || '';
window.sourceReady=()=>selectedImg().endsWith('/jobs/3/artifacts/2');
const ready=Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype,'readyState');
Object.defineProperty(HTMLMediaElement.prototype,'readyState',{...ready,get(){
  if(window.waitMeta && this.matches('#sw-review-target video'))return 0;
  return ready.get.call(this);
}});
"""


def exercise(frontend=None, shots=None, old=False):
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_AUTO_START_WORKER="0")
    with bc.isolated_browser(PROBE, frontend=frontend) as (c, token), closing(c.s):
        sid = seed(token)
        js = c.eval

        def test(label, expr):
            if bc.wait_for(c, f"Boolean({expr})", timeout=6) is not True:
                raise AssertionError(label, js("""[location.hash,window.__errs,
                    q('#cp-modal')?.hidden,q('#view-root')?.innerText.slice(0,320)]"""))
            print("通过", label, flush=True)

        def click(sel):
            test("入口可点 " + sel, f"visible(q('{sel}'))")
            js(f"q('{sel}').click()")

        def capture(name):
            bc.capture(c, shots, ("改前-" if old else "改后-") + name, delay=160)

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#composition")
        click("[data-new-comp]")
        test("合成阻塞指向原镜", f"problem() && JSON.parse(problem().dataset.goto).shot_id==={sid}")
        js("change('#cp-fps',16);window.breakShot=true")
        test("预检参数已填", "problem() && +q('#cp-fps').value===16")
        js("problem().click()")
        test("模拟读取中断", "window.blocked && document.body.innerText.includes('暂时读不到这一镜')")
        capture("预检读取中断")
        print("中断后预检仍在", js("visible(q('#cp-modal'))"), flush=True)
        if not old:
            test("失败保留预检参数", "visible(q('#cp-modal')) && +q('#cp-fps').value===16")
            js("window.breakShot=false;problem().click()")
            test("重试定位原镜", f"location.hash==='#shot/0/a{sid}' && visible(q('#sw-edit')) && !visible(q('#cp-modal'))")
        bc.mc.go(c, bc.BASE + "/#generate")
        click('[data-queue-scope="succeeded"]')
        click('[data-inspect-job="3"]')
        test("混合清单保留原下标", "q('[data-gd-artifact]')?.options.length===3")
        js("change('[data-gd-artifact]',2)")
        test("检查未签文件", "sourceReady()")
        capture("当前产物")
        click("[data-gd-shot]")
        test("打开原作业", "q('#sw-review-version')?.value==='3' && visible(q('#sw-review-target img'))")
        capture("审核落点")
        print("原下标 2，实际落点", js("q('[data-review-file]')?.value"), flush=True)
        if old:
            return
        test("审核直达同一件且不继承签字", """q('[data-review-file]')?.value==='2' &&
            q('#sw-review-target img')?.src.endsWith('/jobs/3/artifacts/2') &&
            q('.sd-version .chip')?.innerText.includes('待审核')""")
        test("可返回原队列", "q('#sw-back').innerText.includes('生成')")
        click("#sw-back")
        test("找回原作业原筛选和原件", """sourceReady() && q('#gen-status').value==='succeeded' &&
            q('[data-gd-artifact]').value==='2' && q('[data-inspect-job="3"]').getAttribute('aria-pressed')==='true'""")
        capture("回到队列")
        import jobfiles
        from repositories.jobs import jobs

        click("[data-gd-shot]")
        test("再次核对原件", "q('[data-review-file]')?.value==='2'")
        bc.viewport(c, 390, 844)
        js("sessionStorage.setItem('olderJob','1')")
        doc = json.dumps(js("fresh"))
        c.cmd("Page.reload", ignoreCache=True)
        test("全新文档", "window.fresh && fresh!==" + doc + " && document.readyState==='complete'")
        test("手机刷新保留原件和来源", """q('[data-review-file]')?.value==='2' &&
            visible(q('#sw-review-target img')) && q('#sw-back')?.innerText.includes('生成') &&
            document.documentElement.scrollWidth<=innerWidth+1""")
        test("首屏清单外按作业号补读", "window.readOlder")
        js("sessionStorage.removeItem('olderJob')")
        capture("手机刷新")
        click("#sw-back")
        test("重载后按原件返回", "sourceReady()")
        bc.viewport(c, 1440, 900)
        # 同路径、同字节数的内容变化也必须拦截。仅操作隔离样例。
        file = jobfiles.ensure_dirs(3)[1] / "05-警觉回眸复测.png"
        data = file.read_bytes()
        file.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        click("[data-gd-shot]")
        test("同名等长换件阻断", """q('#view-root [role=alert]')?.innerText.includes('原产物已变化') &&
            !q('#sw-review-target') && !q('[data-jsign]') && q('#sw-back').innerText.includes('生成')""")
        click("#sw-back")
        test("返回时不自动替换原件", """q('[data-job-inspector]')?.dataset.id==='3' &&
            !selectedImg() && visible(q('[data-gd-reload]'))""")
        js("window.reviewOffline=true")
        click("[data-gd-reload]")
        test("无版本仅可预览与重读", """!!selectedImg() && visible(q('[data-gd-reload]')) &&
            !q('[data-gd-shot]')""")
        js("""(async()=>{const {store}=await import('/js/store.js');
            window.reviewOffline=false;window.previousReads=window.reviewReads;
            const can=store.can.bind(store); window.restoreCan=()=>{store.can=can};
            store.can=code=>code!=='review:read' && can(code)})()""")
        click("[data-gd-reload]")
        test("只读镜头权限不读取审核接口", """!!selectedImg() && visible(q('[data-gd-shot]')) &&
            previousReads===window.reviewReads""")
        js("restoreCan()")
        test("用户可主动重读", "!!selectedImg() && !window.__errs.length")
        click('[data-inspect-job="5"]')
        test("预览指定视频", """q('.ac-media video')?.src.includes('/jobs/5/') && q('.ac-media video').readyState>=2""")
        js("q('.ac-media video').currentTime=.35")
        test("定位视频", "Math.abs(q('.ac-media video').currentTime-.35)<.02")
        js("window.waitMeta=true")
        click("[data-gd-shot]")
        test("视频元数据等待中", "visible(q('#sw-review-target video')) && !q('#sw-review-target video').readyState")
        doc = json.dumps(js("fresh"))
        c.cmd("Page.reload", ignoreCache=True)
        test("元数据未到时硬刷新", "window.fresh && fresh!==" + doc + " && document.readyState==='complete'")
        test("视频入镜保留位置", """q('#sw-review-target video')?.src.includes('/jobs/5/') &&
            Math.abs(q('#sw-review-target video').currentTime-.35)<.02""")
        js("q('#sw-review-target video').currentTime=.55")
        test("工作台修改时间", "Math.abs(q('#sw-review-target video').currentTime-.55)<.02")
        click("#sw-back")
        test("视频返回保留位置", """q('.ac-media video')?.src.includes('/jobs/5/') &&
            Math.abs(q('.ac-media video').currentTime-.55)<.02 && !window.__errs.length""")
        assert len(jobs.ids_for_project(jobs.get(3)["project_id"])) == 7
        state = bc.api("/api/jobs/3/review", token)
        assert not any(item["anchor"] == "artifact:2" for item in state["signatures"])


DESK = "js/workspace/generation-desk.js"
SHOT = "js/views/shot-workbench.js"
MUTATIONS = [
    ("js/goto.js", "gotoEntry({ ...entry, onEnter: closeModal });", "closeModal(); gotoEntry(entry);",
     "失败保留预检参数"),
    (DESK, "sourceMedia:media,", "sourceMedia:null,", "审核直达同一件且不继承签字"),
    (SHOT, "queue ? '返回生成中心' : work", "queue ? '分镜表' : work", "可返回原队列"),
    ("js/studio/screen.js", "queue:!!queue", "queue:false", "手机刷新保留原件和来源"),
    (SHOT, "if (source ? !choice || reviewMediaIndex(reviewTarget) !== choice.index :", "if (source ? false :",
     "同名等长换件阻断"),
    (DESK, "result.version !== media.artifact_version", "false", "返回时不自动替换原件"),
    ("js/studio/screen.js", "seat.time = entry.generationOrigin.time;", "seat.time = 0;", "视频入镜保留位置"),
    (DESK, "seekMedia(aside.querySelector('.ac-media video'), previous.time, signal);", "", "视频返回保留位置"),
    (DESK, "const unverified = selected && !selected.artifact_version;", "const unverified = false;",
     "无版本仅可预览与重读"),
    (DESK, "const review = store.can('review:read');", "const review = true;", "只读镜头权限不读取审核接口"),
    (SHOT, "origin.time = reviewVideo.currentTime;", "origin.time = 0;", "视频返回保留位置"),
]


def mutate(index):
    path, original, change, expected = MUTATIONS[index]
    with bc.mutated_frontend(path, original, change) as frontend:
        try:
            exercise(frontend)
        except AssertionError as err:
            if not err.args or err.args[0] != expected:
                raise
            print("精确拦截", expected)
        else:
            raise AssertionError("漏拦 " + expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    args = parser.parse_args()
    if not __debug__:
        parser.error("请开启断言。")
    if args.case is not None:
        mutate(args.case)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-B", "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, args.screenshots, bool(args.before))
