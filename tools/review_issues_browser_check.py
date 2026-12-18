"""画面问题真浏览器验收，临时库、独立服务与本地 FFmpeg 测试片。"""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path

import production_browser_check as bc
import shot_desk_browser_check as desk
from nav_keyboard_browser_check import press

mc = bc.mc


def check_handoff(c, token, jid):
    """独立挂载同一个问题面板，复验对照入口不能越过版本、权限与未保存草稿。"""
    url = f"/api/jobs/{jid}/review-issues"
    before = bc.api(url, token)["items"]
    c.eval("""(async () => {
      const { issuePanelHtml, bindReviewIssues } = await import('/js/review-issues.js');
      const { api } = await import('/js/api.js');
      const job = await api.jobReview(ISSUE_JOB_ID);
      window.issueProbe = (overrides = {}) => {
        const version = {...job, ...overrides};
        const host = document.createElement('div'), controller = new AbortController();
        document.body.append(host);
        host.innerHTML = issuePanelHtml(version, {preview:true});
        const find = sel => host.querySelector(sel);
        const panel = find('.ri-panel'), video = find('video');
        const api = bindReviewIssues(host, version, {signal:controller.signal});
        return {api, panel, video, find, close:() => {controller.abort();host.remove()}};
      };
      window.probe = issueProbe();
      return true;
    })()""".replace("ISSUE_JOB_ID", str(jid)))
    assert bc.wait_for(c, "probe.api.canEdit() && probe.video.readyState>=1")
    assert c.eval("""[-1, NaN, 1.5, 999999].every(startMs=>!probe.api.openAt({startMs})) &&
      !probe.api.openAt({startMs:0,note:'x'.repeat(501)}) && !probe.api.hasDraft()""")
    c.eval("probe.find('[data-ri-locate]').click()")
    assert bc.wait_for(c, "visible(probe.find('.ri-pin'))")
    assert c.eval("""probe.api.openAt({startMs:413,note:'核对 <em> 方向'})""")
    assert bc.wait_for(c, """!probe.video.seeking && probe.video.paused && probe.video.currentTime===.413 &&
      probe.panel.open && probe.api.hasDraft() && !probe.api.canEdit() && probe.find('.ri-pin').hidden &&
      probe.find('[name=start]').valueAsNumber===.413 && probe.find('textarea').value==='核对 <em> 方向' &&
      document.activeElement===probe.find('.ri-layer')"""), "打开新标注须清除旧定位"
    assert c.eval("""(() => {
      probe.find('[type=submit]').click();
      if (!probe.find('.ri-message').innerText.includes('先在画面')) return false;
      probe.find('textarea').value='保留我的草稿';
      probe.panel.open=false;
      return !probe.api.openAt({startMs:805,note:'不应覆盖'}) && !probe.panel.open &&
        probe.find('textarea').value==='保留我的草稿' && probe.video.currentTime===.413;
    })()"""), "折叠面板仍保护未保存意见"
    c.eval("probe.close()")
    for overrides in ("{base_version:'过期'}", "{can_sign:false}"):
        c.eval(f"window.probe=issueProbe({overrides});true")
        assert bc.wait_for(c, "!probe.panel.hasAttribute('aria-busy') && probe.video.readyState>=1")
        assert c.eval("!probe.api.canEdit() && !probe.api.openAt({startMs:400}) && !probe.api.hasDraft()")
        c.eval("probe.close()")
    assert before == bc.api(url, token)["items"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 跨镜标注精确预填、重选位置、草稿保护、过期及只读拦截")


def check(c, token, sid, jid, out, sample_frames):
    def wait(condition, name):
        assert bc.wait_for(c, condition), (name, c.eval("""[location.hash, window.__errs,
            q('.ri-message')?.textContent,q('.ri-count')?.textContent]"""))
        print("通过 ·", name, flush=True)

    def click(selector):
        assert c.eval(f"visible(q('{selector}'))"), selector
        c.eval(f"q('{selector}').click()")

    def tap(dx, dy):
        x, y = c.eval(f"""(() => {{const b=q('.ri-layer').getBoundingClientRect();
          return [b.left+b.width*{dx},b.top+b.height*{dy}]}})()""")
        for action in ("mousePressed", "mouseReleased"):
            c.cmd("Input.dispatchMouseEvent", type=action, x=x, y=y, button="left", clickCount=1)

    def resize(width, height):
        c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 500)

    resize(1440, 900)
    url = f"/api/jobs/{jid}/review-issues"
    c.cmd("Page.navigate", url=f"{mc.BASE}/#shot/0/a{sid}")
    wait("window.first > 0 && q('.ri-count')?.textContent==='暂无'", "旧链接与默认标注入口")
    click(".ri-panel summary")
    wait("visible(q('[data-ri-add]')) && q('#sw-review-target video').readyState>=2", "画面就绪")
    c.eval("""window.player=q('#sw-review-target video');player.currentTime=0.7;
        window.screenEl=q('[data-issue-screen]');screenEl.style.aspectRatio='2/1'""")
    click("[data-ri-add]")
    press(c, "ArrowRight")
    assert c.eval("player.isConnected && visible(q('.ri-pin')) && q('.ri-position').textContent.includes('51%')")
    press(c, "Escape")
    click("[data-ri-add]")
    c.eval("screenEl.scrollIntoView({block:'center',behavior:'instant'})")
    tap(.02, .5)
    wait("q('.ri-message').textContent.includes('黑边') && !visible(q('.ri-pin'))", "黑边不计入坐标")
    c.eval("screenEl.style.aspectRatio='16/9';screenEl.scrollIntoView({block:'center',behavior:'instant'})")
    tap(.38, .74)
    note = "右肩浪纹跳动，核对这一段的衣纹衔接。" if sample_frames else "核对这个位置的明暗变化。"
    c.eval(f"""q('.ri-editor textarea').value='{note}';
        q('.ri-editor [name=end]').value=1.2;q('.ri-editor select').selectedIndex=1""")
    click(".ri-editor [type=submit]")
    wait(f"visible(q('[data-ri-locate]')) && q('.ri-row p').textContent==='{note}'", "保存区间与意见")
    item, = bc.api(url, token)["items"]
    assert abs(item["x"]-.38) < .01 and abs(item["y"]-.74) < .01, "画面坐标"
    assert item["start_ms"] == 700 and item["end_ms"] == 1200 and item["assignee_id"]
    c.eval("player.currentTime=1.8")
    click("[data-ri-locate]")
    wait("player.currentTime===.7 && player.paused && !player.controls && visible(q('.ri-pin'))", "定位原版时间与画面")
    for width, height in [(1440, 960), (390, 844)]:
        resize(width, height)
        if width == 390:
            click("[data-theme-toggle]")
        c.eval("screenEl.scrollIntoView({block:'center',behavior:'instant'})")
        c.eval("q('.ri-row').scrollIntoView({block:'nearest',behavior:'instant'})")
        wait("""(() => {const b=screenEl.getBoundingClientRect(), p=q('.ri-pin').getBoundingClientRect();
             return Math.abs(p.x+p.width/2-b.x-b.width*.38)<3 && Math.abs(p.y+p.height/2-b.y-b.height*.74)<3
             && [document.documentElement,q('#view-root'),q('.ri-panel')].every(e=>e.scrollWidth<=e.clientWidth+1)})()""",
             f"{width} 宽定位与布局")
        if out:
            assert bc.wait_for(c, "player.readyState>=2 && !player.seeking && getComputedStyle(q('[data-ri-locate]')).opacity==='1'")
            c.eval("document.activeElement.blur();new Promise(r=>setTimeout(r,400))")
            out.mkdir(parents=True, exist_ok=True)
            (out / f"issue-{width}.png").write_bytes(base64.b64decode(c.cmd("Page.captureScreenshot", format="png")["data"]))
    click("[data-ri-back]")
    wait("player.controls && !visible(q('.ri-pin'))", "退出后恢复视频控制条")
    click("[data-ri-state=resolve]")
    wait("visible(q('[data-ri-state=reopen]'))", "解决问题")
    assert not bc.api(f"/api/jobs/{jid}/review", token)["signatures"], "解决不能代签"
    resize(1440, 900)
    mc.go(c, f"{mc.BASE}/#review/1")
    wait(f"""visible(q('[data-open-job="{jid}"]'))""", "审核队列")
    click(f'[data-open-job="{jid}"]')
    wait("!!q('#job-review-detail [data-ri-state=reopen]')", "跨页面读取同一条问题")
    click(".ri-panel summary")
    click("[data-ri-state=reopen]")
    wait("visible(q('[data-ri-state=resolve]'))", "重新打开")
    assert bc.api(url, token)["items"][0]["revision"] == 3
    assert not c.eval("window.__errs"), c.eval("window.__errs")

    from db import get_conn
    from tests.test_m3_features import _make_approved_video
    shot = bc.api(f"/api/shots/{sid}/workbench", token)
    new_id = _make_approved_video(shot["project_id"], shot["episode_id"], sid, mc._admin_id(), "blue")["id"]
    with get_conn() as conn:
        conn.execute("UPDATE job SET rework_of_job_id=? WHERE id=?", (jid, new_id))
    mc.go(c, f"{mc.BASE}/#shot/0/a{sid}")
    wait("visible(q('#sw-review-version'))", "返工前版本")
    c.eval(f"""q('#sw-review-version').value='{new_id}';
        q('#sw-review-version').dispatchEvent(new Event('change'))""")
    wait("!!q('[data-ri-copy]') && q('#sw-review-target video')?.readyState>=2", "新版仅引用原意见")
    click(".ri-panel summary")
    assert not c.eval("!!q('[data-ri-state]') || visible(q('.ri-pin'))")
    click("[data-ri-copy]")
    click(".ri-editor [type=submit]")
    wait("q('.ri-message').textContent.includes('先在画面')", "新版不能沿用原位置")
    c.eval("q('.ri-layer').focus()")
    press(c, "ArrowLeft")
    press(c, "Enter")
    c.eval("q('.ri-editor textarea').value += '<em>文字</em>'")
    click(".ri-editor [type=submit]")
    wait("!!q('[data-ri-state=resolve]') && !q('.ri-list em')", "手动重标新版并转义意见")
    new, = bc.api(f"/api/jobs/{new_id}/review-issues", token)["items"]
    assert new["source_issue_id"] == item["id"] and new["x"] == .49
    assert new["note"] == item["note"] + "<em>文字</em>" and bc.api(url, token)["items"][0]["revision"] == 3
    click(f'[data-ri-id="{item["id"]}"] [data-ri-locate]')
    wait(f"""q('#sw-review-target')?.dataset.reviewJob==='{jid}' && visible(q('.ri-pin'))
        && q('#sw-review-target video')?.currentTime===.7""", "按原版本定位，不投射到新版")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    check_handoff(c, token, jid)


def main(frontend=None, out=None, frames=None):
    with bc.isolated_browser(desk.RECORDER, frontend=frontend) as (c, token):
        sid, jid = desk.seed(token, frames)[0]
        if os.environ.get("FASTVIDEO_PILOT_REVIEW_ISSUES") == "0":
            c.cmd("Page.navigate", url=f"{mc.BASE}/#shot/0/a{sid}")
            assert bc.wait_for(c, "window.first > 0 && !q('.ri-panel') && visible(q('#sw-review-note'))")
            print("通过 · 关闭试点仍可签字")
            return
        check(c, token, sid, jid, out, frames)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=["position"])
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--frames", type=Path)
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/review-issues.js", "setPoint({ x, y })", "setPoint({ x: y, y: x })") as copy:
            try:
                main(frontend=copy)
            except AssertionError as error:
                assert "画面坐标" in str(error), error
                print("已拦截 · 交换横纵坐标")
            else:
                raise AssertionError("坐标交换未被拦截")
    else:
        main(out=args.screenshots, frames=args.frames)
