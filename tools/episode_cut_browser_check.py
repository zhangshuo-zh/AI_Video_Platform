"""本集采用、相邻镜连播与工作副本。仅在临时空库建样例，默认用本地生成的色片。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "repeat": ("composition-playback.js", "windowRange?.index ?? Math.max", "Math.max", "连看后仍选中原镜"),
    "neighbors": ("composition-playback.js", "shotWindow(blocks, select.selectedIndex, context)",
                  "shotWindow(blocks, select.selectedIndex, false)", "首镜连看只到第二镜片尾"),
    "version": ("media-playback.js", "seekMedia(player, position.time, signal);",
                "seekMedia(player, 0, signal);", "同集切版保留位置并清空临时区间"),
    "take": ("shot-comparison.js", "saving || !eligible(s) || !valid(s)", "saving || !valid(s)", "未签不能采用"),
    "base": ("cut-versions.js", "working_shot_ids: ids", "working_shot_ids: []", "副本只取改剪的一镜"),
    "time": ("shot-comparison.js", "const t = active.video.currentTime;", "const t = 0;", "换片保留时间"),
}
RECORDER = bc.FORM_RECORDER + """
localStorage.setItem('fv.theme','day');
window.change=(sel,value,event='change')=>{
  const el=q(sel); el.value=String(value); el.dispatchEvent(new Event(event,{bubbles:true}));
};
window.journey=[];
const observe=new MutationObserver(()=>{
  const value=q('[data-cut-now]')?.textContent;
  if(value && journey.at(-1)!==value) journey.push(value);
});
observe.observe(document,{childList:true,subtree:true});
"""


def check(c, token, folder=None, rain=None):
    import jobfiles
    import services
    import worker
    from composition import service
    from repositories.audio import clips
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    def wait(expr, label, timeout=7):
        assert bc.wait_for(c, expr, timeout), (label, c.eval("""[location.hash,window.__errs,journey,
          q('[data-cut-status]')?.innerText,q('[data-cut-time]')?.innerText,q('[data-cut-results]')?.innerText,
          q('#cp-pre')?.innerText,q('#cp-modal-err')?.innerText,q('.toast-host')?.innerText]"""))
        print("通过 ·", label, flush=True)

    def click(selector):
        assert c.eval(f"visible(q('{selector}'))"), selector
        c.eval(f"q('{selector}').click()")

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    uid = bc.mc._admin_id()
    pid = create("/api/projects", name="雨夜旧码头" if rain else "剪辑验收")
    eid = create(f"/api/projects/{pid}/episodes", title="雨夜旧码头" if rain else "第三场")
    count, order = (10, 8) if rain else (3, 2)
    media = rain / "production-tour-20261216/media" if rain else None

    def approve(job):
        reviews.upsert_sign(project_id=pid, target_kind=reviews.JOB, target_id=job["id"], gate_id=None,
                            base_version=services.artifact_version(job), anchor="artifact",
                            decision="approved", note="临时库验收凭据", user_id=uid)

    def take(number, shot, *, trial=False):
        jid = jobs.create({"project_id": pid, "episode_id": eid, "shot_id": shot, "capability": "video",
                           "kind": "video_local", "execution_mode": "local", "provider_code": "mock",
                           "model_code": "试拍" if trial else "选片", "adapter_version": "mock",
                           "prompt_snapshot": "隔离库", "params": {}, "input_refs": [], "created_by": uid})["id"]
        assert jobs.claim_next("cut", 60)["id"] == jid
        _, outputs = jobfiles.ensure_dirs(jid)
        target = outputs / "take.mp4"
        if media:
            repaired = rain / f"rain-repair-20261216/selects/{number:02}.mp4"
            shutil.copyfile(repaired if repaired.is_file() and not trial else media / f"{number:02}.mp4", target)
        else:
            color = "yellow" if trial else ["green", "blue", "red"][number - 1]
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=1.25",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(target)], check=True)
        jobs.succeed(jid, "cut", "", [jobfiles.relative(target)], 5)
        if not trial:
            approve(jobs.get(jid))
        return jid

    def render(comp):
        assert worker.run_once("cut") == comp["job_id"]
        result = service.view(comp["id"])
        assert result["status"] == "succeeded", result["error_message"]
        return result

    shots, versions = [], []
    for n in range(1, count + 1):
        sid = create(f"/api/episodes/{eid}/shots", summary=f"码头 · 第 {n} 镜", duration=4 if rain else 1)
        shots.append(sid)
        versions.append(take(n, sid))
    sid, picked = shots[order - 1], versions[order - 1]
    if media:
        for n, item, kind in [(4, "04_000", "dialogue"), (8, "08_000", "dialogue"), (1, "music", "music")]:
            _, dest = jobfiles.ensure_dirs(versions[n - 1])
            target = dest / f"{item}.wav"
            shutil.copyfile(media / target.name, target)
            audio = clips.create(project_id=pid, episode_id=eid, shot_id=None if kind == "music" else shots[n - 1],
                                 kind=kind, speaker="", text="", created_by=uid)
            from composition.validators import inspect
            clips.finish(audio["id"], status="ready", path=jobfiles.relative(target),
                         duration_ms=inspect(target)["duration_ms"])
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    base = render(service.create(pid, eid, uid, params={"fps": 16, "bgm_ducking": False,
                  "audio_gains_db": {"dialogue": -2, "music": -7}}))
    approve(jobs.get(base["job_id"]))
    trial = take(order, sid, trial=True)
    bc.viewport(c, 1440, 940)
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
    wait("visible(q('[data-panel=preview]'))", "待审试拍可切回预览")
    click("[data-panel=preview]")
    wait("visible(q('[data-open-cut]'))", "预览区有直接选片入口")
    click("[data-open-cut]")
    wait("qa('.wb-ab-pane video').every(v=>v.readyState>=2) && visible(qa('[data-adopt]')[1])", "已签候选可采用")
    wait(f"q('#sw-ab-sel-a').value==='{trial}' && qa('[data-adopt]')[0].disabled", "未签不能采用")
    c.eval("change('#sw-ab-seek',0.45,'input'); change('#sw-ab-sel-a',q('#sw-ab-sel-b').value)")
    wait("q('#sw-ab-vid-a').readyState>=2 && Math.abs(q('#sw-ab-vid-a').currentTime-0.45)<0.06", "换片保留时间")
    c.eval(f"change('#sw-ab-sel-a',{trial})")
    wait("q('#sw-ab-vid-a').readyState>=2 && qa('[data-adopt]')[0].disabled", "切回试拍恢复限制")
    click('[data-pane="b"] [data-cut-focus]')
    c.eval("change('[data-cut-in]',300,'input')")
    wait("q('[data-cut-time]').innerText.includes('0.3 秒') && visible(qa('[data-adopt]')[1])", "剪辑 B 入点")
    click('[data-pane="b"] [data-adopt]')
    wait(f"q('[data-cut-status]').innerText.includes('已采用 #{picked}') && visible(q('[data-cut-undo]'))", "采用 B 并保留撤销")
    bc.capture(c, folder, "01-ab")
    click("[data-cut-undo]")
    assert bc.wait_for(c, "q('[data-cut-status]').innerText.includes('已恢复自动选片')"), "撤销上次采用"
    assert not bc.api(f"/api/shots/{sid}/workbench", token)["videos"]["adopted"]
    click('[data-pane="b"] [data-adopt]')
    assert bc.wait_for(c, f"q('[data-cut-status]').innerText.includes('已采用 #{picked}')"), "重新采用"
    bc.viewport(c, 390, 790)
    assert bc.wait_for(c, """q('#sw-ab-modal .modal-body').scrollWidth <= q('#sw-ab-modal .modal-body').clientWidth
        && document.documentElement.scrollWidth<=innerWidth"""), "窄屏对比不能横向溢出"
    bc.viewport(c, 1440, 940)
    click("[data-cut-context]")
    wait("journey.length>=3 && q('[data-cut-sequence]').hidden", "相邻镜连播完成", 21)
    labels = c.eval("journey")
    assert [label.split(" · ")[0] for label in labels] == [f"第 {i} 镜" for i in range(order - 1, order + 2)], labels
    assert f"#{picked}" in labels[1] and "候选 B" in labels[1]
    click("#sw-ab-close")
    wait(f"q('.cut-tools')?.innerText.includes('本集采用 #{picked}') && q('#sw-trim-in-num').value==='300'", "采用与剪点回显")
    assert bc.wait_for(c, """visible(q('#sw-stage-player')) && Math.abs(q('#sw-stage-player').currentTime-0.3)<0.05"""), \
        "采用后返回同一播放位置"
    for _ in range(3):
        approve(jobs.get(take(order, sid, trial=True)))
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
    wait(f"q('#sw-stage-player')?.src.endsWith('/jobs/{picked}/artifacts/0')", "连续三次已签试拍仍用采用版")
    assert not c.eval("window.__errs")
    changes = bc.api(f"/api/episodes/{eid}/change-impact", token)
    assert changes["baseline"]["id"] == base["id"]
    edited, = [x for x in changes["items"] if x["edits"]]
    assert edited["shot_id"] == sid and edited["selection"]["job_id"] == picked
    assert edited["edits"] == ["剪点"] and edited["trim"] == {"trim_in_ms": [0, 300]}
    assert edited["cuts"] == [[order - 1, order], [order, order + 1]]
    # 这批模拟旧库作业没有输入快照。只有实际改过剪点的一镜应出现在展开区。
    bc.mc.go(c, bc.BASE + "/#production")
    wait(f"q('[data-change-list] > details summary')?.innerText.includes('来源待确认 {count - 1} 镜')"
         f" && q('[data-change-list] > article')?.dataset.changeShot==='{sid}'"
         " && qa('[data-change-list] > article').length===1"
         " && q('[data-change-list] > article').innerText.includes('剪辑复核')"
         " && !q('[data-change-list] > article').innerText.includes('加入返工')", "历史记录折叠，采用镜仅提示剪点差异")
    c.eval("q('[data-changes]').scrollIntoView({block:'center'})")
    bc.capture(c, folder, "04-impact")
    bc.mc.go(c, bc.BASE + "/#composition")
    wait(f"visible(q('[data-open-comp=\"{base['id']}\"]'))", "成片列表")
    click(f'[data-open-comp="{base["id"]}"]')
    summary = "1 镜变化 · 缩短 0.3 秒"
    wait(f"visible(q('[data-cut-copy]')) && q('[data-cut-summary]')?.innerText.includes('{summary}')",
         "历史版与工作版相差一镜", 15)
    wait("q('.cp-video')?.readyState>=2 && visible(q('[data-cp-shot]'))", "成片可按冻结镜头定位")
    first, second = base["timeline"]["shots"][:2]
    stop = (second["start_ms"] + second["duration_ms"]) / 1000
    c.eval("q('.cp-video').muted=true;q('.cp-video').playbackRate=4;change('[data-cp-shot]',0)")
    click("[data-cp-neighbors]")
    wait(f"q('.cp-video').paused && Math.abs(q('.cp-video').currentTime - {stop}) < .02", "首镜连看只到第二镜片尾")
    wait("q('[data-cp-shot]').selectedIndex===0", "连看后仍选中原镜，可直接重播")
    click("[data-cp-one]")
    wait(f"q('.cp-video').paused && Math.abs(q('.cp-video').currentTime - {first['duration_ms']/1000}) < .02",
         "单镜在冻结尾点停止")
    wait("q('[data-cp-shot]').selectedIndex===0", "切点正好是下镜起点时不自动跳镜")
    wait(f"q('[data-diff-shot=\"{sid}\"]')?.innerText.includes('剪点')", "定位改剪镜")
    bc.capture(c, folder, "02-changes")
    click(f'[data-diff-go="{sid}"]')
    assert bc.wait_for(c, f"""visible(q('#sw-ab-close')) && q('#sw-ab-sel-a').value==='{picked}'"""), \
        "从差异行进入相邻镜对比时，主画面必须是工作版"
    click("#sw-ab-close")
    bc.mc.go(c, bc.BASE + "/#composition")
    assert bc.wait_for(c, f"""visible(q('[data-open-comp="{base['id']}"]'))""")
    click(f'[data-open-comp="{base["id"]}"]')
    assert bc.wait_for(c, "visible(q('[data-cut-copy]'))", 15)
    click('[data-cut-copy]')
    wait(f"q('#cp-pre [data-cut-summary]')?.innerText.includes('{summary}')", "副本只取改剪的一镜", 15)
    wait("q('#cp-fps').value==='16' && !q('#cp-ducking').checked && q('[data-cp-gain=music]').value==='-7'", "混音与帧率继承")
    bc.viewport(c, 390, 790)
    assert bc.wait_for(c, """q('#cp-modal .modal-body').scrollWidth<=q('#cp-modal .modal-body').clientWidth
        && document.documentElement.scrollWidth<=innerWidth"""), "窄屏副本不能横向溢出"
    bc.viewport(c, 1440, 940)
    click("[data-copy-none]")
    wait("q('#cp-pre [data-cut-summary]')?.innerText.includes('0 镜变化')", "一键恢复原版", 15)
    click("[data-cp-cancel]")
    assert len(service.list_for_project(pid)) == 1
    click("[data-cut-copy]")
    wait(f"q('#cp-pre [data-cut-summary]')?.innerText.includes('{summary}')", "取消不写库，仍可复制", 15)
    bc.capture(c, folder, "03-copy")
    click("[data-cp-ok]")
    wait(f"q('[data-composition-id]')?.dataset.compositionId && q('[data-composition-id]').dataset.compositionId!=='{base['id']}'",
         "新建独立成片作业", 15)
    new = render(service.list_for_project(pid)[0])
    assert new["total_duration_ms"] == base["total_duration_ms"] - 300
    assert new["params"]["audio_gains_db"] == base["params"]["audio_gains_db"]
    assert [s["video"] for s in base["timeline"]["shots"]] == [s["video"] for s in new["timeline"]["shots"]]
    assert service.view(base["id"])["timeline"] == base["timeline"]
    wait("q('[data-cut-other]')?.options.length===2", "可选另一历史版", 12)
    c.eval(f"change('[data-cut-other]',{base['id']})")
    wait("q('[data-cut-summary]')?.innerText.includes('延长 0.3 秒')", "历史版本互比")
    wait("q('.cp-video')?.readyState>=2", "新成片可播放")
    c.eval("q('.cp-video').muted=true;q('.cp-video').currentTime=.3")
    click("[data-cp-mark]")
    c.eval("q('.cp-video').currentTime=.1")
    click("[data-cp-mark]")
    wait("q('[data-cp-range]').innerText.includes('之后') && q('[data-cp-replay]').hidden", "倒序终点无法成段")
    c.eval("q('.cp-video').currentTime=.8")
    click("[data-cp-mark]")
    click("[data-cp-replay]")
    wait("q('.cp-video').currentTime<.65 && !q('.cp-video').paused", "重播从区间起点开始")
    wait("q('.cp-video').paused && Math.abs(q('.cp-video').currentTime-.8)<.02", "精确停在标记终点")
    click(f'[data-open-comp="{base["id"]}"]')
    wait(f"q('[data-composition-id]')?.dataset.compositionId==='{base['id']}' && q('[data-cp-replay]').hidden"
         " && q('.cp-video')?.paused && Math.abs(q('.cp-video').currentTime-.8)<.02",
         "同集切版保留位置并清空临时区间")
    assert not c.eval("window.__errs")
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
    wait("visible(q('[data-panel=preview]'))", "刷新后可进入预览")
    click("[data-panel=preview]")
    wait("visible(q('[data-cut-clear]'))", "可撤回")
    click("[data-cut-clear]")
    wait("q('.cut-tools')?.innerText.includes('自动选片') && !q('[data-cut-clear]')", "恢复自动选片")
    assert not c.eval("window.__errs")
    changes = bc.api(f"/api/episodes/{eid}/change-impact", token)
    assert changes["baseline"]["id"] == base["id"], "未签副本不能顶替上次签字基准"
    edited, = [x for x in changes["items"] if x["edits"]]
    assert edited["shot_id"] == sid and set(edited["edits"]) == {"换片", "剪点"}
    print("通过 · 撤回采用后识别换片，仍对照已签版", flush=True)
    decoded_samples = []
    if media:
        for comp in (base, new):
            path = jobfiles.resolve_artifact(comp["output_path"])
            pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:a:0",
                                           "-ac", "1", "-ar", "48000", "-f", "s16le", "-"])
            count = len(pcm) // 2
            expected = comp["total_duration_ms"] * 48
            assert abs(count - expected) <= 1024, (comp["version"], count, expected)
            decoded_samples.append(count)
        print("通过 · 两版解码音频样本数与时间线一致", decoded_samples, flush=True)
    if folder:
        for comp in [base, new]:
            shutil.copyfile(jobfiles.resolve_artifact(comp["output_path"]), folder / f"v{comp['version']}.mp4")
        (folder / "cuts.json").write_text(json.dumps({
            "sequence": labels, "shot": order, "approved_trials_after_adoption": 3,
            "decoded_audio_samples_48000hz": decoded_samples,
            "versions": [{key: comp[key] for key in ["version", "duration_ms", "total_duration_ms", "sha256",
                         "params", "shot_count", "audio_count"]} for comp in (base, new)],
        }, ensure_ascii=False, indent=2))
    print("通过 · 两次真实 FFmpeg 输出，旧版快照未修改", flush=True)


def main(frontend=None, output=None, rain=None):
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, output, rain)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--rain", type=Path, help="已有实拍样例的 deliverables 目录")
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
        main(output=args.output, rain=args.rain)
