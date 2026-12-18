"""单作业多文件的审核、截帧与预演。隔离空库、真实浏览器和 FFmpeg 测试片。"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import production_browser_check as bc

RECORDER = bc.SIGN_RECORDER + """
localStorage.setItem('fv.theme', 'day');
window.change = (selector,value) => {
  const el=q(selector); el.value=String(value); el.dispatchEvent(new Event('change'));
};
window.isBlue = el => {
  if (!el || (el.tagName==='VIDEO' ? el.readyState<2 : !el.naturalWidth)) return false;
  const ctx=document.createElement('canvas').getContext('2d');
  ctx.drawImage(el,0,0,1,1);
  const [r,g,b]=ctx.getImageData(0,0,1,1).data;
  return b>220 && r<20 && g<20;
};
const original=window.fetch;
window.fetch=(input,init)=>{
  const url=new URL(input.url || input, location.href);
  if(url.pathname.endsWith('/review-checklist')) {
    const index=url.searchParams.get('artifact_index');
    if(init.body) window.savedCheck={...JSON.parse(init.body),index};
    else window.inspected=index;
  }
  if(url.pathname.endsWith('/extract-frame')) window.frame=JSON.parse(init.body);
  if(url.pathname.endsWith('/review-batch')) window.batch=JSON.parse(init.body);
  if(url.pathname.endsWith('/composition-precheck')) window.mode=url.searchParams.get('mode');
  return original(input,init);
};
"""

# 每次只改临时前端副本中的一处。即使其余检查仍绿，对应的指定断言必须失败。
MUTATIONS = {
    "anchor": ("views/shot-workbench.js", "anchor: reviewTarget.anchor", "anchor: 'artifact'", "只签所见第二件"),
    "frame": ("shot-frames.js", "artifact_index: index", "artifact_index: 0", "截帧使用第二件"),
    "mode": ("views/composition.js", "subtitles.path(), mode", "subtitles.path(), 'standard'", "切至预演重新检查"),
}


def seed(token):
    import jobfiles
    from repositories.jobs import jobs
    from tests.test_m3_features import _make_approved_video

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    pid = create("/api/projects", name="审核选件")
    uid = bc.mc._admin_id()

    def pair(kind, ext):
        eid = create(f"/api/projects/{pid}/episodes", title=kind)
        sid = create(f"/api/episodes/{eid}/shots", summary="归船", duration=1)
        if kind == "video":
            _make_approved_video(pid, eid, sid, uid, "green")
        jid = jobs.create({
            "project_id": pid, "episode_id": eid, "shot_id": sid, "capability": kind,
            "kind": "video_local" if kind == "video" else kind, "execution_mode": "local", "provider_code": "mock",
            "model_code": "mock-1", "adapter_version": "mock", "prompt_snapshot": "两件",
            "params": {}, "input_refs": [], "created_by": uid,
        })["id"]
        assert jobs.claim_next("binding", 60)["id"] == jid
        _, folder = jobfiles.ensure_dirs(jid)
        paths = []
        for color in ("red", "blue"):
            path = folder / f"{color}.{ext}"
            opts = ["-c:v", "libx264", "-pix_fmt", "yuv420p"] if kind == "video" else ["-frames:v", "1"]
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=1",
                            *opts, str(path)], check=True)
            paths.append(jobfiles.relative(path))
        jobs.succeed(jid, "binding", "", paths, 10)
        return eid, sid, jid

    eid, sid, video = pair("video", "mp4")
    second, _, image = pair("image", "png")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return sid, video, image, second


def check(c, token, screenshots=None):
    def wait(expr, label):
        assert bc.wait_for(c, expr), (label, c.eval("""[location.hash,window.__errs,window.signBody,
            q('[data-review-reason]')?.innerText,q('#cp-pre')?.innerText,q('.toast-host')?.innerText,
            q('#sw-stage-player')?.src,q('#sw-stage-player')?.readyState,q('.wb-spotlight-head')?.innerText]"""))
        print("通过 ·", label, flush=True)

    def click(selector):
        assert c.eval(f"visible(q('{selector}'))"), selector
        c.eval(f"q('{selector}').click()")

    def review(jid):
        return bc.api(f"/api/jobs/{jid}/review", token)

    sid, video, image, second = seed(token)
    version = review(video)["base_version"]
    bc.viewport(c, 1440, 900)
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
    wait("""visible(q('[data-review-file]')) && q('[data-review-file]').value==='' &&
      !q('#sw-review-target video') && !q('[data-jsign=approved]')""", "多视频不默认取第一件")
    c.eval("change('[data-review-file]',1)")
    wait("window.inspected==='1' && isBlue(q('#sw-review-target video'))", "蓝片预览与清单同一件")
    c.eval("""q('#sw-review-note').value='蓝片通过';q('#sw-review-note').dispatchEvent(new Event('input'));
      change('[data-review-file]',0)""")
    wait("window.inspected==='0' && q('#sw-review-note')?.value===''", "红片不沿用蓝片意见")
    c.eval("change('[data-review-file]',1)")
    wait("q('#sw-review-note')?.value==='蓝片通过' && isBlue(q('#sw-review-target video'))", "蓝片意见按件恢复")
    bc.capture(c, screenshots, "shot", delay=1250)
    click("#sw-ab-review")
    wait(f"""q('#sw-ab-sel-a').value==='{video}' && q('#sw-ab-vid-a').src.endsWith('/artifacts/1')""",
         "A/B 对比用当前审核件")
    click("#sw-ab-close")
    click("[data-frame-capture=review] button")
    wait("window.frame?.artifact_index===1 && visible(q('[data-frame-capture=review] a[download]'))", "截帧使用第二件")
    assert c.eval("frame.expected_artifact_version") == version
    c.eval("""(async()=>{
      for(const code of qa('#sw-checks [data-state=pass]').map(b=>b.dataset.check)){
        q(`#sw-checks [data-state=pass][data-check="${code}"]`).click();
        while(q('#sw-checks').hasAttribute('aria-busy')) await new Promise(requestAnimationFrame);
      }
    })()""")
    wait("window.savedCheck?.index==='1' && visible(q('[data-jsign=approved]'))", "清单写入绑定件号")
    assert c.eval("savedCheck.base_version") == version
    click("[data-jsign=approved]")
    wait("window.signBody?.anchor==='artifact:1'", "只签所见第二件")
    wait("q('[data-review-reason]')?.innerText.includes('当前通过的是第 2 件')", "审核工作台显示有效选件")
    click("[data-panel=preview]")
    wait("isBlue(q('#sw-stage-player')) && q('.wb-spotlight-head').innerText.includes('第 2 件')", "正式舞台显示已签蓝片")
    assert review(video)["media_index"] == 1
    assert not c.eval("window.__errs")

    bc.mc.go(c, bc.BASE + f"/#review/1/a{image}")
    wait("visible(q('[data-review-file]')) && !q('#job-review-detail img')", "多图未选件时不展示其他图")
    c.eval("change('[data-review-file]',1)")
    wait("isBlue(q('#job-review-detail img')) && window.inspected==='1'", "审核中心明确预览蓝图")
    bc.viewport(c, 390, 760)
    wait("""[q('#job-review-detail'), q('.cr-layout'), q('#view-root')].every(e=>e.scrollWidth-e.clientWidth<=1)""",
         "390 像素审核无横向溢出")
    bc.capture(c, screenshots, "mobile")
    bc.viewport(c, 1440, 900)
    c.eval("qa('#job-review-detail [data-state=pass]').forEach(b=>b.click())")
    approve = '[data-jsign=approved][data-anchor="artifact:1"]'
    wait(f"visible(q('{approve}'))", "签字只对当前图开放")
    click(approve)
    wait("""window.signBody?.anchor==='artifact:1' && q('tr.sel')?.innerText.includes('已通过 · 第 2 件')""", "审核队列显示签字选件")
    assert review(image)["media_index"] == 1
    bc.capture(c, screenshots, "review")
    click(f'[data-pick="{image}"]')
    wait("visible(q('[data-batch=approved]'))", "整条审核入口")
    click("[data-batch=approved]")
    wait("window.batch?.items.length===1 && !q('[data-batch=approved]')", "批量签字回读")
    assert c.eval("batch.items[0].base_version") == review(image)["base_version"]
    assert not c.eval("window.__errs")

    bc.mc.go(c, bc.BASE + "/#composition")
    click("[data-new-comp]")
    c.eval(f"change('#cp-ep',{second})")
    wait("window.mode==='standard' && q('#cp-pre .chip')?.textContent==='阻塞'", "只有图时正式合成被拦截")
    c.eval("change('#cp-mode','animatic')")
    wait("window.mode==='animatic' && q('#cp-pre').innerText.includes('静帧预演')", "切至预演重新检查")
    c.eval("change('#cp-mode','standard')")
    wait("window.mode==='standard' && q('#cp-pre .chip')?.textContent==='阻塞'", "切回正式合成恢复阻塞")
    assert not c.eval("window.__errs")

    # 构造同一个版本两件都通过，确认没有任何默认播放、退回错误件后可以继续。
    bc.api(f"/api/jobs/{image}/review-sign", token, "POST", {
        "anchor": "artifact:0", "decision": "approved", "base_version": review(image)["base_version"],
    })
    bc.mc.go(c, bc.BASE + f"/#review/1/a{image}")
    wait("""q('[data-review-reason]')?.textContent.includes('退回') &&
         !q('#job-review-detail img') && q('[data-review-file]')?.value===''""", "签字冲突不预选任一件")
    bc.capture(c, screenshots, "conflict")
    c.eval("change('[data-review-file]',0)")
    reject = '[data-jsign=returned][data-anchor="artifact:0"]'
    wait(f"visible(q('{reject}')) && q('#job-review-detail img')?.src.endsWith('/artifacts/0')", "只退回第一件")
    click(reject)
    wait("isBlue(q('#job-review-detail img')) && q('tr.sel').innerText.includes('第 2 件')", "冲突解除恢复唯一通过项")
    assert review(image)["media_index"] == 1
    assert not c.eval("window.__errs")

    import jobfiles
    from repositories.jobs import jobs

    # 仅在本脚本的临时空库中模拟绕过平台改写已签文件。保留路径和大小。
    path = jobfiles.artifact_at(jobs.get(video)["result_paths_json"], 1)
    content = path.read_bytes()
    path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    bc.mc.go(c, bc.BASE + f"/#review/1/a{video}")
    wait("""q('tr.sel')?.innerText.includes('旧签字已失效') &&
         !!q('[data-review-reason]') && !q('#job-review-detail video')""", "同大小改写后旧签字失效")
    assert not c.eval("window.__errs")


def main(frontend=None, screenshots=None):
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutation:
        source, old, new, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + source, old, new) as changed:
            try:
                main(frontend=changed)
            except AssertionError as error:
                assert expected in str(error), error
                print("已拦截 ·", expected)
            else:
                raise AssertionError("未拦截变异 " + args.mutation)
    else:
        main(screenshots=args.screenshots)
