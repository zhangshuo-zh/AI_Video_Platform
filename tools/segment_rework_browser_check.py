"""真实 Chrome 选段、首尾帧、提交、返回候选、拼接。补拍结果用本地短片代替模型执行。"""
import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch as patch_method

import production_browser_check as bc
from nav_keyboard_browser_check import press


def clips(folder, rain):
    if rain:
        return rain / "raw/08a.mp4", rain / "raw/08c.mp4"
    results = []
    for count, color in [(65, "testsrc2"), (25, "color=c=blue")]:
        output = folder / f"{count}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        color + ("=" if count == 65 else ":") + "s=320x192:r=16",
                        "-frames:v", str(count), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)], check=True)
        results.append(output)
    return results


def check(c, token, folder, screens, rain):
    import jobfiles
    import worker
    from db import get_conn
    from repositories.jobs import jobs
    from services.production_pkg import segment_media
    from tests.test_composition import _approve

    def api(url, data=None):
        return bc.api(url, token, "GET" if data is None else "POST", data)

    def wait(expr, name):
        assert bc.wait_for(c, expr, timeout=12), (name, c.eval("""[location.hash,window.__errs,
          q('.sr-status')?.innerText,q('#jm-error')?.innerText,q('#jm-rework-context')?.innerText,
          q('#jm-route')?.innerText,q('#sw-media-error')?.innerText,q('.toast')?.innerText,
          qa('.sw-splices,.sr-layout section,.sr-layout section *').filter(el=>el.scrollWidth>el.clientWidth+1)
          .map(el=>[el.id,el.className,el.tagName,el.scrollWidth,el.clientWidth]).slice(0,6),
          q('.sw-splices')?.innerText,q('#jm-forecast')?.innerText]"""))

    def click(sel):
        wait(f"visible(q('{sel}'))", sel)
        c.eval(f"q('{sel}').click()")

    def reload_document(ready):
        # 强刷返回时旧页面的同一任务仍可能可见，只让新文档满足后续进度断言。
        fragment, previous = c.eval("[location.hash, performance.timeOrigin]")
        c.cmd("Page.reload", ignoreCache=True)
        bc.mc.wait_document(c, fragment, ready, previous, timeout=12)

    def enter(start):
        c.eval(f"""q('#sr-in').value={start};q('#sr-in').dispatchEvent(new Event('input')); true""")

    def extract():
        click("#sr-anchors")
        wait("visible(q('#sr-generate')) && qa('#sr-images img').every(i=>i.naturalWidth>0)", "两帧可读")

    def run_splice(*, fail=False, reload=False):
        wait("visible(q('.sw-splices [data-stop]')) && !q('.sr-dialog')", "拼接进入队列")
        task = c.eval("Number(q('.sw-splices [data-splice-id]').dataset.spliceId)")
        selector = f'.sw-splices [data-splice-id="{task}"]'
        if reload:
            reload_document(selector)
            wait(f"visible(q('{selector} [data-stop]'))", "刷新恢复同一任务")
            assert "等待合成槽" in c.eval(f"q('{selector}').innerText"), "刷新恢复排队进度"
            c.eval(f"q('{selector}').scrollIntoView({{block:'center'}});true")
            bc.capture(c, screens, f"restore-{'rain' if rain else 'demo'}", delay=1400)
            encode = segment_media._encode
            focus_kept = False

            def observe_running(*args):
                nonlocal focus_kept
                # 在真正编码前同步刷新，保证快机器也能看到已经写入的处理中阶段。
                reload_document(selector)
                wait(f"q('{selector} progress')?.value===0.25 && q('{selector}').innerText.includes('拼接画面')",
                     "运行中重新载入恢复同一阶段")
                assert jobs.get(task)["status"] == "running"
                c.eval(f"window.beforePoll=q('{selector} [data-stop]');window.beforePoll.focus();true")
                wait(f"document.activeElement===q('{selector} [data-stop]')", "取消按钮可用键盘聚焦")
                bc.capture(c, screens, f"running-{'rain' if rain else 'demo'}", delay=1200)
                wait("!window.beforePoll.isConnected", "作业进度轮询")
                focus_kept = c.eval(f"document.activeElement===q('{selector} [data-stop]')")
                return encode(*args)

            with patch_method.object(segment_media, "_encode", observe_running):
                assert worker.run_once("splice-check") == task
        else:
            assert worker.run_once("splice-check") == task
        row = jobs.get(task)
        if fail:
            assert row["status"] == "failed", row["error_message"]
            wait(f"visible(q('{selector} [data-retry]')) && q('{selector}').innerText.includes('25 帧')",
                 "严格模式拦截多出的一帧")
            assert api(f"/api/jobs/{original}/review")["signatures"] == signed
            return
        assert row["status"] == "succeeded", row["error_message"]
        if reload:
            assert focus_kept, "进度更新保留键盘焦点"
        click(selector + " [data-open]")

    def check_result(original):
        wait(f"!q('.sr-dialog') && Number(q('#sw-review-version')?.value)>{original}", "选中新版")
        current = c.eval("Number(q('#sw-review-version').value)")
        wait("q('#sw-review-target video')?.readyState>=1", "新版浏览器可读")
        assert abs(c.eval("q('#sw-review-target video').duration") - 65 / 16) < 0.001
        row = jobs.get(current)
        segment = json.loads(row["params_json"])["segment"]
        assert (segment["source_job_id"], segment["start_frame"], segment["end_frame"]) == (original, 41, 65)
        assert segment["retained_frames"] == 41 and segment["trimmed_frames"] == 1
        assert "局部返工" in c.eval("q('#sw-review-version').selectedOptions[0].textContent")
        assert api(f"/api/jobs/{original}/review")["signatures"] == signed
        assert not api(f"/api/jobs/{current}/review")["signatures"]
        return row, segment

    source, patch = clips(folder, rain)
    pid = api("/api/projects", {"name": "雨夜旧码头" if rain else "选段验收"})["id"]
    eid = api(f"/api/projects/{pid}/episodes", {"title": "雨夜接头"})["id"]
    for i in range(7 if rain else 1):
        other = api(f"/api/episodes/{eid}/shots", {"summary": f"前镜 {i+1}", "duration": 2})["id"]
    sid = api(f"/api/episodes/{eid}/shots", {"summary": "收住话音，安静注视", "duration": 4})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    api("/api/models", {"capability": "video", "backend": "local", "provider": "mlx-video",
                        "model_code": "wan2.2-i2v-a14b", "artifact_path": str(folder)})
    if not rain:
        # 只在临时项目构造计量样本。真实旧码头素材不补造回执。
        with get_conn() as conn:
            for frames, elapsed in ((65, 40000), (65, 60000), (25, 20000), (25, 30000)):
                conn.execute("""INSERT INTO job (project_id,episode_id,shot_id,capability,kind,execution_mode,
                    provider_code,model_code,status,elapsed_ms,params_json,segment_source_json)
                    VALUES (?,?,?,'video','video_local','local','mlx-video','wan2.2-i2v-a14b','succeeded',?,?,?)""",
                    (pid, eid, other if frames == 65 else None, elapsed,
                     json.dumps({"width": 320, "height": 192, "frames": frames}),
                     json.dumps({"shot_id": other}) if frames == 25 else None))
    bc.viewport(c, 1440, 960)
    c.cmd("Page.navigate", url=f"{bc.BASE}/#shot/0/a{sid}")
    click("#sw-import-media")
    bc.choose_file(c, "#sw-media-file", source)
    click("#sw-media-submit")
    wait("visible(q('#sw-segment'))", "原片定位")
    original = c.eval("Number(q('#sw-review-version').value)")
    _approve(jobs.get(original), pid, bc.mc._admin_id())
    signed = api(f"/api/jobs/{original}/review")["signatures"]
    assert signed[0]["decision"] == "approved"
    click("#sw-segment")
    wait("q('#sr-source')?.readyState>=2", "原片解码")
    enter(66)
    assert c.eval("q('#sr-anchors').disabled && q('#sr-replace').disabled")
    enter(42)
    assert c.eval("q('#sr-range').textContent.startsWith('24 帧')"), "所选帧号首尾均计入"
    wait("!!q('[data-plan=segment]')", "方案比较加载")
    assert "25 帧" in c.eval("q('[data-plan=segment]').innerText"), "按实际生成帧数比价"
    if not rain:
        assert "50 秒" in c.eval("q('[data-plan=whole]').innerText")
        assert "25 秒" in c.eval("q('[data-plan=segment]').innerText")
        c.eval("q('[data-sr-forecast] input').value='1.58'")
        click("[data-sr-forecast] [data-rate] button")
        wait("q('[data-plan=segment]').innerText.includes('0.010972')", "按片段实际规格试算时价")
    else:
        assert "缺少依据" in c.eval("q('[data-plan=segment]').innerText")
    click("#sr-preview")
    wait("q('#sr-source').currentTime>=2.56", "从选段起点试播")
    extract()
    enter(43)
    assert c.eval("q('#sr-images').hidden"), "改段时废弃原锚点"
    enter(42)
    extract()
    bc.choose_file(c, "#sr-file", patch)
    wait("visible(q('#sr-replace'))", "补拍预览")
    for width in [1440, 390]:
        bc.viewport(c, width, 960 if width > 500 else 844)
        wait("qa('.sr-dialog .modal-body,.sr-layout section').every(el=>el.scrollWidth<=el.clientWidth+1)",
             "桌面与窄屏不横向溢出")
        bc.capture(c, screens, f"segment-{'rain-' if rain else ''}{width}", delay=1400)
    bc.viewport(c, 1440, 960)
    click("#sr-replace")
    run_splice(fail=True)
    click(".sw-splices [data-retry]")
    wait("visible(q('.sw-splices [data-stop]'))", "失败可以重试")
    click(".sw-splices [data-stop]")
    wait("q('.sw-splices')?.innerText.includes('已取消')", "取消排队拼接")
    click("#sw-segment")
    wait("q('#sr-source')?.readyState>=2", "重新选段")
    enter(42)
    bc.choose_file(c, "#sr-file", patch)
    wait("visible(q('#sr-replace'))", "再次补拍预览")
    click("#sr-trim")
    click("#sr-replace")
    run_splice(reload=True)
    row, part = check_result(original)
    assert part["replacement_job_id"] is None
    if rain and screens:
        out = screens.parent
        shutil.copyfile(jobfiles.resolve_artifact(json.loads(row["result_paths_json"])[0]), out / "08-segment.mp4")
        (out / "08-segment.json").write_text(json.dumps(part, ensure_ascii=False, indent=2))
    print("通过 · 65 帧原片、区间外 41 帧不变、拒绝误切、确认裁尾后 24 帧替换、原签字保留", flush=True)

    # 再次使用同一版原片，经生成中心实际入队。仅替代耗时模型执行，前后读写都走真实接口。
    c.eval(f"""q('#sw-review-version').value='{original}';
      q('#sw-review-version').dispatchEvent(new Event('change'));true""")
    wait(f"q('#sw-review-target')?.dataset.reviewJob==='{original}'", "切回原片")
    click("#sw-segment")
    wait("q('#sr-source')?.readyState>=2", "原片可播放")
    enter(42)
    extract()
    click("#sr-generate")
    wait("visible(q('#jm-submit')) && q('#jm-rework-context')?.innerText.includes('24 帧')", "片段生成上下文")
    wait("q('[data-param=frames]')?.value==='25' && q('[data-param=last_frame_image]')?.value", "预填首尾帧与帧数")
    assert c.eval("q('#jm-project').disabled && q('#jm-capability').disabled")
    if not rain:
        wait("q('#jm-forecast')?.innerText.includes('25 秒')", "提交前查同模型片段样本")
    click("#jm-submit")
    wait("visible(q('[data-segment-return]'))", "真实片段作业入队")
    queued = jobs.claim_next("test-segment", 60)
    assert queued and queued["shot_id"] is None and queued["episode_id"] == eid, "补拍片段不能成为整镜"
    records = api(f"/api/shots/{sid}/workbench")["videos"]["jobs"]
    assert {r["job_id"] for r in records if r["status"] == "succeeded"} == {original, row["id"]}
    assert queued["id"] not in {r["job_id"] for r in records}
    jid = queued["id"]
    _, outputs = jobfiles.ensure_dirs(jid)
    target = outputs / "patch.mp4"
    shutil.copyfile(patch, target)
    jobs.succeed(jid, "test-segment", "", [jobfiles.relative(target)], 1 if rain else 23500)
    reload_document(f'[data-job="{jid}"]')
    click(f'[data-job="{jid}"]')
    wait("visible(q('[data-segment-return]'))", "重新读取已完成作业")
    click("[data-segment-return]")
    wait("q('#sr-in')?.value==='42' && visible(q('#sr-replace'))", "返回原片选区并预选同源片段")
    assert c.eval("q('#sr-candidate').selectedOptions[0].textContent").startswith(f"#{jid} ")
    enter(44)
    assert c.eval("q('#sr-replace').disabled"), "区间不匹配无法确认"
    enter(42)
    click("#sr-trim")
    click("#sr-replace")
    run_splice()
    _, next_part = check_result(original)
    assert next_part["replacement_job_id"] == jid
    click("#sw-segment")
    wait("!!q('#sr-in')", "新版可再次返工")
    press(c, "Escape")
    wait("!q('.sr-dialog')", "关闭")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 首尾帧预填、真实提交、独立短片、同版回跳、选区锁定和显式拼接", flush=True)
    if not rain:
        bc.mc.go(c, bc.BASE + "/#production")
        wait("visible(q('[data-schedule]'))", "排期分组")
        schedule = c.eval("q('[data-schedule]').innerText")
        assert "50 秒" in schedule and "65 帧" in schedule and "25 帧" not in schedule, schedule
        click("#pb-production-cost")
        wait("qa('.pcost-item').some(el=>el.innerText.includes('实际差额 -1.5 秒'))", "冻结预估与实际作业核对")
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("通过 · 排期排除片段与失败拼接，片段预估 25 秒与模拟执行 23.5 秒核对", flush=True)


def main(args, frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token), TemporaryDirectory() as tmp:
        check(c, token, Path(tmp), args.screenshots, args.rain)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--rain", type=Path)
    parser.add_argument("--mutation", choices=["interval", "stale", "match", "restore", "forecast", "focus"])
    args = parser.parse_args()
    if args.mutation:
        old, new, expected = {
            "focus": ("if (focusedTask) {", "if (false) {", "进度更新保留键盘焦点"),
            "restore": ("排队中，等待合成槽", "已完成", "刷新恢复排队进度"),
            "forecast": ("* 4 + 1", "* 4 + 5", "按实际生成帧数比价"),
            "interval": ("first.valueAsNumber - 1", "first.valueAsNumber", "所选帧号首尾均计入"),
            "stale": ("q('#sr-images').hidden = true", "q('#sr-images').hidden = false", "改段时废弃原锚点"),
            "match": ("|| !ready || !clipMatches()", "|| !ready", "区间不匹配无法确认"),
        }[args.mutation]
        module = {"restore": "splice-tasks", "focus": "splice-tasks", "forecast": "video-forecast"}.get(
            args.mutation, "segment-rework")
        with bc.mutated_frontend(f"js/{module}.js", old, new) as copy:
            try:
                main(args, copy)
            except AssertionError as exc:
                if str(exc) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
    else:
        main(args)
