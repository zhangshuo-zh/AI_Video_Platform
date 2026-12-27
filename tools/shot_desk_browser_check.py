"""真浏览器单镜工作区。临时空库写五条待审视频，逐条定位、退回、回读，记录操作成本。"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
from pathlib import Path

import production_browser_check as bc
from nav_keyboard_browser_check import press

mc = bc.mc
RECORDER = r"""
localStorage.setItem('fv.theme', 'day');
window.q = s => document.querySelector(s);
window.visible = e => !!(e && e.getClientRects().length && !e.disabled);
window.until = async fn => {
  const start = performance.now();
  while(!fn()) {
    if(performance.now()-start>5000) throw Error(location.hash + ' 等待超时 ' + fn);
    await new Promise(requestAnimationFrame);
  }
};
window.first = 0;
const watch = new MutationObserver(() => {
  if (!visible(q('#sw-review-note'))) return;
  watch.disconnect();
  window.first = performance.now();
});
watch.observe(document, {childList:true, subtree:true});
"""
# 每条都在临时前端副本上单独验证；回归断言不可依赖副本存在。
MUTATIONS = (
    ("shot-desk.js", "shots[index + 1]", "shots[index + 2]", "逐镜定位"),
    ("shot-desk.js", "event.target.closest('input,select,textarea,video,audio,",
     "event.target.closest('input,select,video,audio,", "输入保护"),
    ("views/shot-workbench.js", "checks.innerHTML = checklistHtml(next, { compact: true, meter: true });",
     "renderView('shot'); return;", "清单保留播放器"),
    ("views/shot-workbench.js", "versionPosition(reviewVideo, scope, target)", "null", "镜头换版保留播放位置"),
)


def seed(token, frames=None):
    import jobfiles
    from repositories.jobs import jobs

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    pid = create("/api/projects", name="潮汐异动 · 审片室", art_style="2d")
    eid = create(f"/api/projects/{pid}/episodes", title="潮声")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    shots = []
    for i, (summary, color) in enumerate(zip(
        ["雾起，听澜停下脚步", "她听见水下的回声", "微光掠过发梢", "听澜回眸，望向远处", "潮声渐远"],
        ["teal", "orange", "violet", "blue", "green"], strict=True
    )):
        sid = create(f"/api/episodes/{eid}/shots", summary=summary, duration=2, shot_size="近景",
                     camera_move="缓推", aspect="16:9", prompt="海风吹动发梢")
        job = jobs.create({
            "project_id": pid, "episode_id": eid, "shot_id": sid, "capability": "video",
            "kind": "video_local", "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1",
            "adapter_version": "mock", "prompt_snapshot": summary, "params": {}, "input_refs": [],
            "created_by": mc._admin_id(),
        })
        jid = job["id"]
        assert jobs.claim_next("desk-test", 60)["id"] == jid
        _, outputs = jobfiles.ensure_dirs(jid)
        video = outputs / f"{jid}.mp4"
        source = ["-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=2"]
        if frames:
            source = ["-loop", "1", "-i", str(frames / ["04.png", "05.png", "05-wide.png", "06.png", "04.png"][i]),
                      "-t", "2", "-vf", "scale=960:540:force_original_aspect_ratio=decrease,pad=960:540:(ow-iw)/2:(oh-ih)/2"]
        subprocess.run(["ffmpeg", "-v", "error", *source, "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(video)], check=True)
        jobs.succeed(jid, "desk-test", "", [jobfiles.relative(video)], 10)
        shots.append([sid, jid])
    return shots


def measure(c, token, shots, baseline=False):
    # 同一脚本只改变换镜方式。首个可操作时间从文档开始计，整组耗时从脚本开始至末条写回可见。
    c.cmd("Page.navigate", url=f"{mc.BASE}/#shot/0/a{shots[0][0]}")
    assert bc.wait_for(c, "window.first > 0"), c.eval("window.__errs")
    steps = """
    (async (shots, before) => {
      const start = performance.now();
      let returns = 0, wrong = 0;
      for (const [i,[sid, job]] of shots.entries()) {
        if(i){
          if(before){
            q('#sw-back').click();
            await until(()=>visible(q('[data-shot-wb="'+sid+'"]')));
            returns++;
            q('[data-shot-wb="'+sid+'"]').click();
          } else {
            await until(()=>visible(q('[data-step=next]')));
            q('[data-step=next]').click();
          }
        }
        await until(()=>visible(q('#sw-review-note')) && !q('#sw-rework'));
        if(!location.hash.endsWith('/a'+sid) || Number(q('#sw-review-target').dataset.reviewJob)!==job) {
          wrong++; break;
        }
        const player = q('#sw-review-target video');
        player.scrollIntoView({block:'center'});
        if(player.preload === 'none') player.load();
        await until(()=>player.readyState>=2);
        const note = q('#sw-review-note');
        note.scrollIntoView({block:'center'});
        note.value = '第 '+(i+1)+' 镜 · 请复核转场';
        note.dispatchEvent(new Event('input', {bubbles:true}));
        q('[data-jsign=returned]').click();
        await until(()=>visible(q('#sw-rework')));
      }
      return {first_ms:Math.round(window.first),returns,wrong,total_ms:Math.round(performance.now()-start)};
    })"""
    result = c.eval(steps + f"({json.dumps(shots)}, {json.dumps(baseline)})")
    print("五镜实测", result, flush=True)
    assert result["wrong"] == 0 and result["returns"] == (4 if baseline else 0), "逐镜定位"
    for i, (sid, job) in enumerate(shots):
        data = bc.api(f"/api/shots/{sid}/workbench", token)
        saved = next(row["sign"] for row in data["videos"]["jobs"] if row["job_id"] == job)
        assert saved["decision"] == "returned" and saved["note"] == f"第 {i+1} 镜 · 请复核转场"
    return result


def check(c, token, shots, out=None):
    def wait(condition, name):
        assert bc.wait_for(c, condition), (name, c.eval("[location.hash, window.__errs]"))
        print("通过 ·", name, flush=True)

    def click(selector):
        assert c.eval(f"visible(q('{selector}'))"), selector
        c.eval(f"q('{selector}').click()")

    wait("q('[data-step=next]')?.disabled && !q('.sw-other-sections')?.open", "末镜边界与折叠档案")
    # 直接打开已退回的镜头，查看并选中源作业。
    click(f'[data-jump="{shots[1][0]}"]')
    wait(f"q('[aria-current=step]')?.dataset.jump==='{shots[1][0]}'", "点选镜号")
    click("[data-panel=review]")
    if not c.eval("visible(q('#sw-review-note'))"):
        c.eval("q('#sw-review-version').selectedIndex=1;q('#sw-review-version').dispatchEvent(new Event('change'))")
    wait("visible(q('#sw-review-note')) && q('#sw-review-target video').readyState>=2", "指定版本可播放")
    c.eval("""window.note=q('#sw-review-note'); note.value='镜头二草稿';note.dispatchEvent(new Event('input'));
      note.focus();window.player=q('#sw-review-target video');player.currentTime=0.7;
      window.editRoute=location.hash;
      window.arrowClicks=0;
      q('[data-step=next]').addEventListener('click',()=>window.arrowClicks++,{once:true})""")
    press(c, "ArrowRight")
    c.eval("new Promise(r=>setTimeout(r,220))")
    assert c.eval(f"""note.isConnected && document.activeElement===note && editRoute===location.hash &&
      !window.arrowClicks && q('[aria-current=step]')?.dataset.jump==='{shots[1][0]}'"""), "输入保护"
    click("[data-check][data-state=pass]")
    wait("visible(q('[data-check].primary')) && player.isConnected && player.currentTime>0.6"
         " && note.value==='镜头二草稿'", "清单保留播放器")
    click("[data-panel=preview]")
    c.eval("const t=q('#sw-trim-in-num'); t.value=300; t.dispatchEvent(new Event('input',{bubbles:true}));t.focus()")
    press(c, "ArrowRight")
    assert c.eval("t.isConnected && !!q('[data-step=prev]')"), "粗剪操作触发换镜"
    c.eval("t.blur()")
    press(c, "ArrowLeft")
    wait("q('[data-step=prev]')?.disabled", "方向键换镜与首镜边界")
    click("[data-step=next]")
    wait("q('#sw-trim-in-num')?.value==='300' && !!q('[data-step=prev]')", "粗剪草稿回填")
    click("[data-panel=review]")
    if not c.eval("visible(q('#sw-review-note'))"):
        c.eval("q('#sw-review-version').selectedIndex=1;q('#sw-review-version').dispatchEvent(new Event('change'))")
    wait("q('#sw-review-note')?.value==='镜头二草稿'", "按作业恢复意见")
    click(".sw-other-sections summary")
    assert c.eval("visible(q('.wb-frame-bridge')) && !q('.wb-frame-thumb')")
    click(".wb-frame-bridge [data-add-frame=last]")
    wait("document.activeElement.id==='sw-last-frame'", "空帧入口聚焦尾帧")
    press(c, "ArrowRight")
    assert c.eval("!q('#sw-modal').hidden && +q('[aria-current=step]').dataset.jump") == shots[1][0]
    press(c, "Escape")
    wait("q('#sw-modal').hidden", "退出设定")
    c.eval("q('.sw-other-sections').open=false; q('#view-root').scrollTop=0; window.scrollTo(0,0)")
    for width, height in [(1440, 900), (1280, 800), (320, 568), (390, 844)]:
        c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 500)
        for theme in ["day", "night"]:
            for _ in range(3):
                if c.eval("document.documentElement.dataset.theme") == theme:
                    break
                click("[data-theme-toggle]")
            assert c.eval("document.documentElement.dataset.theme") == theme
            for panel in ["preview", "review"]:
                click(f'[data-panel="{panel}"]')
                c.eval("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
                layout = c.eval("""[document.documentElement,q('#view-root'),q('.shot-desk'),
                  q('#sw-panel-review'),q('#sw-panel-preview')].map(el=>el.scrollWidth-el.clientWidth)""")
                assert max(layout) <= 1, (width, theme, panel, layout)
                assert c.eval("""(() => {
                  const rect = selector=>q(selector).getBoundingClientRect();
                  const tab = rect('[data-panel=review]'), meta = rect('.sd-meta');
                  return (meta.left>=tab.right || meta.top>=tab.bottom)
                    && rect('#ep-pick').bottom<=rect('.topbar').bottom;
                })()"""), (width, theme, panel, "标签或顶栏被遮挡")
                if panel == "review":
                    if width <= 390:
                        assert c.eval("""parseFloat(getComputedStyle(q('.sd-version label')).fontSize)>0""")
                        tree = c.cmd("Accessibility.getFullAXTree")["nodes"]
                        assert any(not item.get("ignored") and item.get("role",{}).get("value") in ("combobox","button")
                                   and item.get("name",{}).get("value")=="审核版本" for item in tree), (width,theme,"版本选择器无名称")
                    assert c.eval("""(() => {
                      const video=q('#sw-review-target video').getBoundingClientRect();
                      if(video.top<q('.topbar').getBoundingClientRect().bottom || video.bottom>innerHeight ||
                          video.width<200 || video.height<100 || !q('#sw-review-target .sd-rail')) return false;
                      const checks=[...document.querySelectorAll('#sw-checks [data-state=pass]')];
                      return checks.length && (innerWidth<960 || checks.every(b=>{
                        const r=b.getBoundingClientRect();
                        return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                      }));
                    })()"""), (width, theme, "审核首屏与核对按钮")
                if out:
                    if panel == "review":
                        assert bc.wait_for(c, "q('#sw-review-target video').readyState>=2")
                    (out / f"{width}-{theme}-{panel}.png").write_bytes(
                        base64.b64decode(c.cmd("Page.captureScreenshot", format="png")["data"]))
            print(f"通过 · {width} {theme} 两面板无横向溢出", flush=True)
    # 保持同一版切到窄屏。让短摘要变成长摘要，检查箭头显隐没有使行宽反复变化。
    c.eval("""window.originalSummary=q('.sd-summary span').textContent;
      q('.sd-summary span').textContent='同镜长摘要'.repeat(20)""")
    wait("visible(q('.sd-summary'))", "短摘要溢出后可展开")
    click(".sd-summary")
    assert c.eval("""q('.sd-summary').getAttribute('aria-expanded')==='true' &&
      q('.sd-summary span').scrollHeight<=q('.sd-summary span').clientHeight+1""")
    click(".sd-summary")
    c.eval("q('.sd-summary span').textContent=originalSummary")
    wait("q('.sd-summary').disabled", "短摘要恢复")
    click("[aria-controls=sw-create]")
    assert c.eval("document.activeElement.id==='sw-copy-video-prompt' && q('#sw-create').getBoundingClientRect().top<innerHeight")
    c.eval("window.scrollTo(0,0)")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    # 新增一条已审核视频。旧退回版本的意见不能串入新版，切回仍应在。
    from tests.test_m3_features import _make_approved_video

    sid, original_job = shots[1]
    shot = bc.api(f"/api/shots/{sid}/workbench", token)
    approved = _make_approved_video(shot["project_id"], shot["episode_id"], sid, mc._admin_id(), "purple")
    click("[data-step=prev]")
    wait("q('[data-step=prev]')?.disabled", "由夜间主题返回首镜")
    click("[data-step=next]")
    wait(f"visible(q('#sw-stage-player')) && q('#sw-stage-player').src.includes('/jobs/{approved['id']}/')",
         "旧退回与新正式版各自展示")
    click("[data-panel=review]")
    wait("q('#sw-review-note')?.value==='镜头二草稿'", "旧版意见仍在")
    c.eval("""window.chooseVersion=job=>{ const version=q('#sw-review-version');
      version.value=job; version.dispatchEvent(new Event('change',{bubbles:true})); }""")
    wait("q('#sw-review-target video')?.readyState>=2", "换版前原片可见")
    c.eval("q('#sw-review-target video').currentTime=.32")
    c.eval(f"chooseVersion({approved['id']})")
    wait(f"+q('#sw-review-target')?.dataset.reviewJob==={approved['id']} && q('#sw-review-note').value===''",
         "新版本不带旧版意见")
    wait("q('#sw-review-target video')?.paused && Math.abs(q('#sw-review-target video').currentTime-.32)<.02",
         "镜头换版保留播放位置并暂停")
    c.eval("q('#sw-review-note').value='新版意见';q('#sw-review-note').dispatchEvent(new Event('input'))")
    c.eval(f"chooseVersion({original_job})")
    wait("q('#sw-review-note')?.value==='镜头二草稿'", "往返切换两个版本不覆盖意见")
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def main(baseline=False, frames=None, out=None, frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        shots = seed(token, frames)
        measure(c, token, shots, baseline)
        if not baseline:
            check(c, token, shots, out)


def verify_mutation(number):
    name, original, change, reason = MUTATIONS[number]
    with bc.mutated_frontend("js/" + name, original, change) as frontend:
        try:
            main(frontend=frontend)
        except AssertionError as error:
            assert reason in str(error), error
            print("已拦截 ·", reason)
            return
        raise AssertionError(f"未拦截变异 {reason}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", type=int, choices=range(len(MUTATIONS)))
    parser.add_argument("--frames", type=Path, help="可选本地样片帧目录，默认使用 FFmpeg 色片")
    parser.add_argument("--before", type=Path, help="使用改造前的静态目录运行旧路径对照")
    parser.add_argument("--screenshots", type=Path, help="保存日夜主题与窄屏截图的已有目录")
    args = parser.parse_args()
    if args.mutation is None:
        main(baseline=bool(args.before), frames=args.frames, frontend=args.before, out=args.screenshots)
    else:
        verify_mutation(args.mutation)
