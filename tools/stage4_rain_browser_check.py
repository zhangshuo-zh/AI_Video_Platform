"""同一批十条画面、四处换片、两版冻结成片。只在隔离环境导入视频流。"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import subprocess
import time

import production_browser_check as bc
from stage4_trial import REPAIRS, manifest, sources, write_new


def press_button(c, selector):
    # HTMLButtonElement.click() 不提供用户激活。实际命中按钮，不能绕过浏览器播放策略。
    x, y = c.eval("""(async () => {
      const el = q(""" + json.dumps(selector) + """);
      if (!visible(el)) throw new Error('找不到可点击的按钮');
      el.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
      await new Promise(requestAnimationFrame);
      const rect = el.getBoundingClientRect();
      const x = rect.x + rect.width/2, y = rect.y + rect.height/2;
      if (!el.contains(document.elementFromPoint(x,y))) throw new Error('目标被遮挡');
      window.rainClicked = false;
      el.addEventListener('click', e => { window.rainClicked = e.isTrusted; }, {once:true});
      return [x,y];
    })()""")
    for kind in ("mousePressed", "mouseReleased"):
        c.cmd("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
    assert c.eval("window.rainClicked") is True, selector


def check_interruptions(c, wait, first_end):
    """主动暂停、定位和切到其他标签页都不能被误判为播放完毕。"""
    def begin():
        assert c.eval("q('[data-walk]').selectedIndex===0 && q('.cp-video').paused")
        press_button(c, "[data-all]")
        wait("""q('[data-all]').textContent==='停止连播' && !q('.cp-video').paused &&
             !q('.cp-video').seeking && q('.cp-video').readyState>=2""")

    def stopped(index=0):
        wait("q('[data-all]').textContent==='从此处连播' && q('.cp-video').paused")
        state = c.eval("[q('[data-walk]').selectedIndex, q('.cp-video').currentTime]")
        assert state[0] == index, (state, c.eval("rainTrace.slice(-8)"))
        return state[1]

    # 不拖动进度条，直接在距切点复核区间末尾不到 40ms 时暂停。
    c.eval("q('.cp-video').playbackRate=.5")
    begin()
    remaining = c.eval("""new Promise(resolve => {
      const v = q('.cp-video');
      function pauseNearEnd() {
        const left = """ + str(first_end) + """ - v.currentTime;
        if (left > .04 && !v.paused) return requestAnimationFrame(pauseNearEnd);
        v.pause();
        resolve(left);
      }
      pauseNearEnd();
    })""")
    assert 0 < remaining <= .04, remaining
    c.eval("q('.cp-video').playbackRate=1")
    assert abs(stopped() - (first_end - remaining)) < .01
    press_button(c, "[data-single]")
    wait("!q('.cp-video').paused && q('[data-all]').textContent==='从此处连播'")
    assert abs(stopped() - first_end) < .01
    begin()
    press_button(c, "[data-all]")
    stopped()
    begin()
    c.eval("q('[data-walk]').selectedIndex=3; q('[data-walk]').dispatchEvent(new Event('change'))")
    stopped(3)
    c.eval("q('[data-walk]').selectedIndex=0; q('[data-walk]').dispatchEvent(new Event('change'))")
    begin()
    c.eval("q('.cp-video').currentTime+=.2")
    wait("q('[data-all]').textContent==='从此处连播' && !q('.cp-video').paused && !q('.cp-video').seeking")
    c.eval("q('.cp-video').pause()")
    stopped()
    begin()
    press_button(c, ".r4-film summary")
    wait("!q('.r4-film').open")
    stopped()
    press_button(c, ".r4-film summary")
    begin()
    target = c.cmd("Target.createTarget", url="about:blank", background=False)["targetId"]
    try:
        c.cmd("Target.activateTarget", targetId=target)
        wait("document.hidden || !document.hasFocus()")
        stopped()
    finally:
        c.cmd("Target.closeTarget", targetId=target)
        c.cmd("Page.bringToFront")
    wait("!document.hidden && document.hasFocus()")
    stopped()
    # 使用其他播放控件接管后，旧连播不能继续跳段，也不能暂停新播放。
    begin()
    press_button(c, "[data-cp-one]")
    wait("q('[data-all]').textContent==='从此处连播' && !q('.cp-video').paused && !q('.cp-video').seeking")
    c.eval("q('.cp-video').pause()")
    stopped()
    c.eval("""q('.cp-video').play = function(){
      delete this.play;
      return Promise.reject(new DOMException('拒绝播放', 'NotAllowedError'));
    }""")
    press_button(c, "[data-all]")
    wait("q('[data-cp-message]').textContent.includes('无法自动播放') && !q('.cp-video').seeking")
    stopped()
    return remaining


def check_version_switch(c, wait, original_id, current_id):
    c.eval("q('[data-walk]').selectedIndex=0; q('[data-walk]').dispatchEvent(new Event('change'))")
    press_button(c, "[data-all]")
    wait("!q('.cp-video').paused && !q('.cp-video').seeking && q('[data-all]').textContent==='停止连播'")
    c.eval("""window.priorVideo = q('.cp-video');
      document.addEventListener('click', () => { window.switchTime = priorVideo.currentTime; },
        {once:true, capture:true})""")
    for version in (original_id, current_id):
        press_button(c, f'[data-open-comp="{version}"]')
        wait(f"""q('[data-composition-id]')?.dataset.compositionId==='{version}' &&
          !priorVideo.isConnected && priorVideo.paused &&
          q('.cp-video')?.paused && q('.cp-video').readyState>=2 && !q('.cp-video').seeking &&
          Math.abs(q('.cp-video').currentTime-switchTime)<.02""")
    press_button(c, ".r4-film summary")
    wait("visible(q('[data-diff]'))")
    press_button(c, "[data-diff]")
    wait("q('[data-walk]')?.options.length===9")
    assert c.eval("""q('[data-walk]').selectedIndex===0 && q('[data-all]').textContent==='从此处连播'
        && !qa('[data-walk] option').some(o=>o.text.includes('✓'))""")
    return c.eval("[switchTime, q('.cp-video').currentTime]")


def run(c, token, args):
    import jobfiles
    import services
    import worker
    from composition.validators import probe_fps
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    before = manifest(args.materials)
    inventory = dict(sources(args.materials))
    uid = bc.mc._admin_id()
    pid = bc.api("/api/projects", token, "POST", {"name": "雨夜旧码头 · 第四期隔离对照"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "码头换片"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    shots, selected, renders = {}, {}, []

    def add(n, label):
        job = jobs.create({"project_id": pid, "episode_id": eid, "shot_id": shots[n],
                           "capability": "video", "kind": "video_local", "execution_mode": "local",
                           "provider_code": "mock", "model_code": "mock-1", "adapter_version": "mock",
                           "prompt_snapshot": label, "params": {}, "input_refs": [], "created_by": uid})
        jid = job["id"]
        assert jobs.claim_next("stage4-rain", 60)["id"] == jid
        _, folder = jobfiles.ensure_dirs(jid)
        dest = folder / "picture.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(inventory[label]),
                        "-map", "0:v:0", "-an", "-map_metadata", "-1", "-c:v", "copy", str(dest)],
                       timeout=90, check=True)
        jobs.succeed(jid, "stage4-rain", "", [jobfiles.relative(dest)], 1)
        reviews.upsert_sign(project_id=pid, target_kind=reviews.JOB, target_id=jid, gate_id=None,
                            base_version=services.artifact_version(jobs.get(jid)), anchor="artifact",
                            decision="approved", note="隔离样本预置", user_id=uid)
        selected[n] = jid

    def freeze():
        comp = bc.api(f"/api/projects/{pid}/compositions", token, "POST", {"episode_id": eid, "fps": 24})
        t = time.monotonic()
        assert worker.run_once("stage4-rain") == comp["job_id"]
        worker_s = time.monotonic() - t
        data = bc.api(f"/api/compositions/{comp['id']}", token)
        assert data["status"] == "succeeded" and data["sha256"], data.get("error_message")
        assert [s["video"]["job_id"] for s in data["timeline"]["shots"]] == list(selected.values())
        folder = jobfiles.job_dir(comp["job_id"])
        fps, frames = probe_fps(folder / "outputs" / f"{comp['job_id']}-compose.mp4")
        assert fps == data["params"]["fps"] and frames > 0, (fps, frames)
        log = (folder / "logs" / "run.log").read_text(encoding="utf-8", errors="replace")
        renders.append({"version": data["version"], "duration_ms": data["duration_ms"],
                        "sha256": data["sha256"], "worker_s": worker_s, "fps": fps, "frames": frames,
                        "interpolation": [s.split("补帧：")[-1] for s in log.splitlines() if "补帧：" in s]})
        print(json.dumps(renders[-1], ensure_ascii=False), flush=True)
        return data

    for n in range(1,11):
        shots[n] = bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                          {"summary": f"码头 · 第 {n} 镜", "duration": 4})["id"]
        add(n, f"原片-{n:02}")
    original = freeze()
    for n in REPAIRS:
        add(n, f"修订-{n:02}")
    current = freeze()
    assert current["sha256"] != original["sha256"]
    diff = bc.api(f"/api/compositions/{original['id']}/compare", token, "POST", {"other_id": current["id"]})
    assert [r["after"]["seq"] for r in diff["shots"]] == list(REPAIRS), diff["shots"]
    assert diff["cuts"] == [[5,6],[6,7],[7,8],[8,9],[9,10]], diff["cuts"]
    bc.viewport(c, 1440, 900)
    bc.mc.go(c, bc.BASE + f"/#composition/0/a{current['id']}")

    def wait(test):
        if bc.wait_for(c, f"Boolean({test})", timeout=10) is not True:
            raise AssertionError(test, c.eval("[location.hash,window.__errs,window.rainTrace?.slice(-8)]"))

    wait("visible(q('.cp-video')) && q('.cp-video').readyState>=1")
    assert c.eval("qa('[data-cp-shot] option').length") == 10
    if args.variant == "candidate":
        press_button(c, ".r4-film summary")
        wait("visible(q('[data-diff]'))")
        press_button(c, "[data-diff]")
        wait("q('[data-walk]')?.options.length===9")
        assert c.eval("qa('[data-walk] option').map(o=>o.text).filter(t=>t.includes('→'))") == [
            "5 → 6","6 → 7","7 → 8","8 → 9","9 → 10"]
        c.eval("""window.rainTrace=[];
            const v=q('.cp-video');
            for(const type of ['play','playing','pause','ended','seeking','seeked','error']){
              v.addEventListener(type,()=>rainTrace.push([type,q('[data-walk]')?.selectedIndex,v.currentTime]));
            }""")
        # 样例为相邻直切，第一个复查窗以第六镜起点向后 850 ms 为终点。
        first_end = current["timeline"]["shots"][5]["start_ms"]/1000 + .85
        try:
            remaining = check_interruptions(c, wait, first_end)
        finally:
            write_new(args.output / "中断事件.json", json.dumps(c.eval("rainTrace"), ensure_ascii=False, indent=2))
        c.eval("rainTrace.length=0")
        press_button(c, "[data-all]")
        wait("!q('.cp-video').paused")
        limit = time.monotonic() + current["duration_ms"]/1000 + 25
        sequence = []
        while time.monotonic() < limit:
            step, paused, mode = c.eval("[q('[data-walk]').selectedIndex,q('.cp-video').paused,q('[data-all]').textContent]")
            if not sequence or step != sequence[-1]:
                sequence.append(step)
            if paused and mode == "从此处连播":
                break
            time.sleep(.05)
        trace = c.eval("rainTrace")
        write_new(args.output / "播放事件.json", json.dumps(trace, ensure_ascii=False, indent=2))
        assert sequence == list(range(9)) and paused and mode == "从此处连播", (sequence,trace[-12:])
        assert [i for event, i, _ in trace if event == "playing"] == list(range(9)), trace
        assert c.eval("Math.abs(q('.cp-video').currentTime - q('.cp-video').duration) < .02")
        assert not c.eval("qa('[data-walk] option').some(o=>o.text.includes('✓'))")
    bc.capture(c, args.output, "成片-" + args.variant)
    switched = check_version_switch(c, wait, original["id"], current["id"]) if args.variant == "candidate" else None
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    assert before == manifest(args.materials), "素材在运行期间发生了变化"
    write_new(args.output / (args.variant + ".json"), json.dumps({
        "source": before, "variant": args.variant, "renders": renders, "cuts": diff["cuts"],
        "pause_before_end_ms": remaining * 1000 if args.variant == "candidate" else None,
        "switch_positions_s": switched,
        "scope": "仅画面，预置样本签字，Worker 时间不计入人工效率"}, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--variant", required=True, choices=["base", "candidate"])
    p.add_argument("--frontend", type=Path, required=True)
    p.add_argument("--materials", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("必须启用断言")
    args.output.mkdir(parents=True, exist_ok=False)
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=args.frontend) as (c, token), closing(c.s):
        run(c, token, args)


if __name__ == "__main__":
    main()
