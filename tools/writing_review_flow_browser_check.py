"""空项目起步、分镜窄栏、地图待审与手机核对。隔离数据库，使用本地测试图案。"""

import argparse
import json
import os
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
import review_queue_browser_check as review

RECORD = review.RECORD + """
window.onScreen = el => {
  if (!visible(el)) return false;
  const r = el.getBoundingClientRect();
  return r.top >= 0 && r.bottom <= innerHeight && r.left >= -1 && r.right <= innerWidth+1
    && el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
};
window.fits = () => document.documentElement.scrollWidth <= innerWidth + 1;
"""

MUTATION = (
    "js/workspace/review-stage.js",
    "locate(q('[data-rv-unchecked]') || q('.rv-check'))",
    "locate(q('.rv-check'))",
    "一次到首项并可返回",
)


def exercise(pilot, screenshots, frontend=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)),
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        js = c.eval

        def wait(label, expr):
            if bc.wait_for(c, f"Boolean({expr})", timeout=6) is not True:
                snap("failure")
                raise AssertionError((label, js(
                    """[location.hash,innerWidth,window.__errs,document.activeElement?.outerHTML.slice(0,110),
                    q('#view-root')?.innerText.slice(0,350),qa('.toast,[role=alert]').filter(visible).map(el=>el.innerText)]"""
                )))
            print("通过", label, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def fill(selector, text):
            js(f"""(()=>{{const el=q({json.dumps(selector)});el.value={json.dumps(text)};
                el.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")

        def snap(label):
            bc.capture(c, screenshots, ("pilot" if pilot else "classic") + "-" + label)

        def open_project(pid, ready):
            previous = js("performance.timeOrigin")
            c.cmd("Page.navigate", url=f"{bc.BASE}/?p={pid}#writing/2")
            bc.mc.wait_document(c, "writing/2", ready, previous, timeout=6)
            assert js("location.search") == f"?p={pid}"

        def empty_project(title):
            pid = bc.api("/api/projects", token, "POST", {"name": title})["id"]
            bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
            open_project(pid, ".writing-start #ep-create")
            wait("空项目", "window.q && visible(q('.writing-start #ep-create'))")
            return f"/api/projects/{pid}"

        bc.viewport(c, 1280, 800)
        project = empty_project("从原稿开始")
        assert js("!!q('.wr-path')") == pilot
        for width, height in [(1280, 800), (375, 812), (320, 568)]:
            lib.size(c, width, height)
            wait(f"{width} 三步和两个起点", """fits() && ['小说原文','剧本改编','分镜脚本'].every((s,i)=>
                qa('#view-root [data-sub]').some(b=>b.dataset.sub===String(i)&&b.innerText===s&&onScreen(b)))
                && onScreen(q('#doc-import')) && onScreen(q('#ep-create')) && onScreen(q('#ep-title'))
                && q('#doc-import').innerText==='导入原稿并建集' && q('#ep-create').innerText==='先建空白集'""")
            snap(f"empty-{width}")
        click("#doc-import")
        wait("打开小说导入，尚未建集", """visible(q('#nd-save')) && q('#nd-head').innerText==='导入小说原稿'
             && q('#nd-target-episode').value==='new'""")
        click("#nd-cancel")
        assert not bc.api(project + "/episodes", token)
        click("#doc-import")
        fill("#nd-title", "隔离验证")
        fill("#nd-body", "沿着灯火走过长街。")
        click("#nd-save")
        wait("保存后返回小说正文", "q('#doc-text')?.value.trim()==='沿着灯火走过长街。'")
        episodes = bc.api(project + "/episodes", token)
        docs = bc.api(project + "/documents", token)
        assert len(episodes) == len(docs) == 1 and docs[0]["episode_id"] == episodes[0]["id"]
        doc = docs[0]["id"]
        js(lib.NAVIGATE + "('review',{sub:0,reviewPending:2})")
        wait("文档待审数量变化", """q('[data-review-pending]')?.innerText.includes('地图待审 1 条')
            && q('[data-review-pending]').innerText.includes('地图上为 2 条') && qa('[data-open-review]').length===1""")
        click("[data-open-review]")
        wait("打开报告不离开地图待审", "q('#review-first') && q('[data-review-pending]')")
        gate = bc.api(f"/api/documents/{doc}/review-gate", token, "POST", {})
        bc.api(f"/api/documents/{doc}/review-sign", token, "POST",
               {"base_version": gate["base_version"], "anchor": "document", "decision": "approved"})
        js("window.dispatchEvent(new CustomEvent('app:refresh'))")
        wait("整篇签字后待审清空", """q('[data-review-pending]')?.innerText.includes('地图待审 0 条')
            && !q('[data-open-review],#review-detail')""")
        click("[data-review-all]")
        wait("恢复完整文档队列", "q('[data-open-review]') && !q('[data-review-pending]')")
        project = empty_project("从空白集开始")
        click('#view-root [data-sub="1"]')
        wait("剧本页也能从空白集开始", "visible(q('[data-first-episode]')) && visible(q('#doc-import'))")
        click('[data-first-episode]')
        wait("剧本页复用原新建集弹窗", "visible(q('#en-title'))")
        click("#en-cancel")
        js(lib.NAVIGATE + "('writing',{sub:2})")
        fill("#ep-title", "空白集")
        click("#ep-create")
        wait("空白集建成", "q('#shot-new-empty')")
        assert len(bc.api(project + "/episodes", token)) == 1 and not bc.api(project + "/documents", token)

        review.seed(token, False)
        pid = bc.api("/api/context", token)["project_id"]
        lib.size(c, 1280, 800)
        open_project(pid, "[data-shot-wb]")
        wait("分镜操作与三位镜号", """window.q && q('[data-shot-wb]')?.innerText==='镜头工作台'
            && q('[data-shot-grip]')?.innerText.trim()==='001' && (!q('.cs-address') || q('.cs-address option').textContent.startsWith('001'))""")
        for width, height in [(1280, 800), (1024, 768), (375, 812), (320, 568)]:
            lib.size(c, width, height)
            wait(f"{width} 分镜不横溢", """fits() && qa('#shot-episodes [data-pick],.shot-actions,[data-shot-list]').filter(visible)
                .every(el=>el.scrollWidth<=el.clientWidth+1) && (!visible(q('#ep-title')) ||
                  q('.shot-episode-tools').getBoundingClientRect().bottom<=q('#ep-title').getBoundingClientRect().top)
                && getComputedStyle(q('[data-shot-view=table]')).backgroundColor!==getComputedStyle(q('#shot-new')).backgroundColor""")
            snap(f"shots-{width}")
        lib.size(c, 1280, 800)
        js(lib.NAVIGATE + "('review',{sub:1,param:4})")
        wait("完整队列", "qa('[data-pick]').length===7 && q('[data-issue-screen] video')?.readyState>=2")
        click('[data-pick="1"]')
        wait("保留原批签", """q('#batch-review-note') && q('[data-pick="1"]').checked""")
        fill("#batch-review-note", "完整队列意见")
        fill("[data-rv-search]", "#1")
        js(lib.NAVIGATE + "('review',{sub:1,param:undefined,reviewPending:6})")
        wait("地图只显示整条未签作业，隔离全队列选择", """q('[data-review-pending]')?.innerText.includes('地图待审 5 条')
            && q('[data-review-pending]').innerText.includes('地图上为 6 条')
            && q('[data-rv-search]').value==='' && qa('[data-open-job]').filter(visible).length===5
            && !q('[data-open-job="1"],[data-open-job="2"],#batch-review-note')""")
        fill("[data-rv-search]", "#4")
        js(lib.NAVIGATE + "('review',{sub:1,param:undefined,reviewPending:5})")
        wait("再次从地图进入清除旧筛选", "q('[data-rv-search]').value==='' && qa('[data-open-job]').filter(visible).length===5")
        click('[data-pick="3"]')
        wait("地图单独勾选", """q('#batch-review-note')?.value==='' && q('[data-pick="3"]').checked""")
        fill("#batch-review-note", "本批")
        click("[data-batch=rejected]")
        wait("地图批签没有混入普通选择", """q('.selection-receipt') && !q('[data-open-job="3"]')
            && q('[data-review-pending]')?.innerText.includes('地图待审 4 条')
            && sent.some(([p,b])=>p.endsWith('/review-batch') && JSON.parse(b).items.map(x=>x.job_id).join()==='3')""")
        click("[data-review-all]")
        wait("恢复完整队列原勾选和备注", """q('#batch-review-note')?.value==='完整队列意见'
            && q('[data-pick="1"]').checked && qa('[data-open-job]').filter(visible).length===7""")
        js(f"window.offline='/api/projects/{pid}/job-reviews'")
        js(lib.NAVIGATE + "('review',{sub:1,param:undefined,reviewPending:4})")
        wait("地图范围读取失败可重试", "q('[data-review-pending]') && q('[data-queue-error] [data-retry]')")
        js("window.offline=''")
        click("[data-queue-error] [data-retry]")
        wait("重试仍在待审范围", """qa('[data-open-job]').filter(visible).length===4 && q('[data-review-pending]')""")
        snap("pending")
        click('[data-open-job="4"]')
        wait("打开待审详情不离开范围", """q('[data-review-pending]') && q('.rv-check header')?.innerText.includes('#4')
            && q('[data-issue-screen] video')?.readyState>=2 && !visible(q('[data-rv-to-check]'))""")
        for width, height in [(320, 568), (768, 1024)]:
            lib.size(c, width, height)
            wait(f"{width} 审片详情", "visible(q('[data-rv-to-check]')) && q('[data-issue-screen] video')?.readyState>=2")
            lib.tap(c, "[data-rv-to-check]")
            wait("一次到首项并可返回", """document.activeElement===q('[data-rv-unchecked]') && fits() &&
                 onScreen(q('[data-rv-unchecked]')) && onScreen(q('[data-rv-to-screen]'))""")
            snap(f"check-{width}")
            lib.tap(c, "[data-rv-to-screen]")
            wait(f"{width} 返回画面", "onScreen(q('[data-rv-screen]')) && document.activeElement===q('[data-rv-screen]')")
        lib.size(c, 375, 812)
        wait("窄屏保留签字输入框", "visible(q('#job-review-note')) && q('[data-issue-screen] video')?.readyState>=2")
        fill("#job-review-note", "保留这条意见")
        js("window.player=q('[data-issue-screen] video');player.currentTime=.4;q('[data-rv-screen]').scrollIntoView()")
        wait("画面附近显示剩余项", """onScreen(q('[data-rv-to-check]')) && !player.seeking &&
             qa('[data-rv-unchecked]').length>1 && q('[data-rv-to-check]').innerText.includes('还剩 '+qa('[data-rv-unchecked]').length+' 项')
             && q('[data-jsign=approved]').disabled && fits()""")
        snap("player")
        count = js("qa('[data-rv-unchecked]').length")
        lib.tap(c, "[data-rv-to-check]")
        wait("一次到首项并可返回", """document.activeElement===q('[data-rv-unchecked]') &&
             onScreen(q('[data-rv-unchecked]')) && onScreen(q('[data-rv-to-screen]'))""")
        snap("check")
        for i in range(count-1, -1, -1):
            click('[data-rv-unchecked] [data-state=pass]')
            wait(f"还有 {i} 项待核对", f"""qa('[data-rv-unchecked]').length==={i} &&
                q('[data-rv-to-check]').innerText.includes('还剩 {i} 项') && q('[data-jsign=approved]').disabled===Boolean({i})""")
        lib.tap(c, "[data-rv-to-screen]")
        wait("返回保留作业、播放位置和意见", """onScreen(q('[data-rv-screen]')) && q('[data-issue-screen] video')===player
             && Math.abs(player.currentTime-.4)<.05 && q('#job-review-note').value==='保留这条意见'
             && q('.rv-check header').innerText.includes('#4') && fits()""")
        assert not js("window.__errs"), js("window.__errs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("必须开启断言")
    if args.mutation:
        path, before, after, label = MUTATION
        with bc.mutated_frontend(path, before, after) as front:
            try:
                exercise(args.pilot, None, front)
            except AssertionError as error:
                if not error.args or not isinstance(error.args[0], tuple) or error.args[0][0] != label:
                    raise
                print("精确拦截", error.args[0][0])
            else:
                raise AssertionError("未检测到错误的核对定位")
    else:
        exercise(args.pilot, args.screenshots)
