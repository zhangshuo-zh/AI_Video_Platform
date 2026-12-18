"""带自己的两稿、拆解及实拍或生成素材，走一次隔离的 Chrome / FFmpeg 审核。

每镜 01.mp4、02.mp4…，每条对白按镜号 04_000.wav、04_001.wav…，另有
music.wav 和 sfx.wav。加 --batch-media 可一次选择整个素材目录匹配视频。
《雨夜旧码头》专用 --continuity-asset 黑色长条琴盒 可复验第 6、10 镜及中间切点的标注。
只为本次验收创建临时签字，不接入现役项目。仅显式传 --visual-port 时使用指定本机 Ollama。
"""
import argparse
import json
import tempfile
import time
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import production_browser_check as bc
from journey_delivery import (
    MUTATIONS,
    RAIN_USED,
    check_cost_report,
    compare_rain_delivery,
    file_digest,
    verify_export,
)

NOTE = "隔离环境流程验收，内容待导演复核。"


def check(c, token, novel, script, plan, media, output, return_note, batch_media=False, continuity_asset=None,
          rework=False, repair_media=None, cost_report=None, production_queue=False, visual_port=None, visual_model=None,
          visual_references=None, visual_regions=False, feedback_replay=None, sample_replay=None):
    import worker
    from repositories.jobs import jobs

    def wait(expr, label, timeout=9):
        if not bc.wait_for(c, expr, timeout):
            screen("failed")
            raise AssertionError((label, c.eval("""[location.hash,window.__errs,
                q('#cp-modal-err')?.innerText,q('#sw-media-error')?.innerText,
                q('#ex-body')?.innerText.slice(0,220),document.body.innerText.slice(-380)]""")))

    def click(selector):
        wait(f"visible(q('{selector}'))", selector)
        c.eval(f"q('{selector}').click()")

    def double_click(selector):
        wait(f"visible(q('{selector}'))", selector)
        c.eval(f"(()=>{{const b=q('{selector}'); b.click(); b.click();}})()")

    def fill(selector, value, event="input"):
        c.eval(f"q('{selector}').value={json.dumps(value)};q('{selector}').dispatchEvent(new Event('{event}'))")

    def choose(selector, file):
        wait(f"!!q('{selector}')", selector)
        bc.choose_file(c, selector, file)

    def download(selector, suffix, stem="review"):
        with tempfile.TemporaryDirectory() as tmp:
            c.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=tmp)
            click(selector)
            end = time.monotonic() + 12
            while not list(Path(tmp).glob(f"*.{suffix}")) and time.monotonic() < end:
                time.sleep(.1)
            file, = Path(tmp).glob(f"*.{suffix}")
            (output / f"{stem}.{suffix}").write_bytes(file.read_bytes())

    def screen(name):
        bc.capture(c, output, name)
        print("截图", name, flush=True)

    def batch_values(expression):
        values = c.eval(expression)
        while c.eval("!q('#bm-pages').hidden && visible(q('[data-bm-page=\"1\"]'))"):
            click('[data-bm-page="1"]')
            values.extend(c.eval(expression))
        click('[data-bm-tab="all"]')
        return values

    def visit(page):
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        bc.mc.go(c, f"{bc.BASE}/#{page}")
        wait("!!window.q && !!q('#view-root')", page)

    def api(path):
        return bc.api(path, token)

    def from_queue(group, name, *, via_back=True):
        if via_back:
            click(".pt-trail button")
        else:
            visit("production")
        block = f'[data-task-group="{group}"]'
        wait(f"""visible(q('{block} summary')) && !q('.pt-filters [role=status]').innerText.includes('正在')
            && +q('#pb-episode').value === {eid}""", "本集待办 " + name)
        assert not c.eval("q('#pb-shot-tasks [role=alert]')?.innerText")
        assert c.eval(f"q('[data-lead]').dataset.lead === '{group}'"), ("推荐操作", name)
        wait("""q('[data-plan-start]').getBoundingClientRect().top >= 0 &&
             q('[data-plan-start]').getBoundingClientRect().bottom <= innerHeight""", "返回后推荐操作在首屏")
        screen("todo-" + name)
        click("[data-plan-start]")

    def approve_shot(sid, job_id, i):
        codes = c.eval("qa('#sw-checks [data-state=pass]').map(e=>e.dataset.check)")
        assert codes and c.eval("q('[data-jsign=approved]').disabled")
        for code in codes:
            selector = f'[data-check="{code}"][data-state=pass]'
            click(selector)
            wait(f"q('{selector}').classList.contains('primary')", code)
        fill("#sw-review-note", NOTE)
        if i == 4:
            screen("06-review")
        click("[data-jsign=approved]")
        wait("q('.sd-version .chip')?.textContent==='通过' && !q('#sw-review-target')?.inert", "该镜头已签")
        assert api(f"/api/shots/{sid}/workbench")["videos"]["formal_job_id"] == job_id
        return codes

    def approve_delivery(cid, jid, review, stem, replacements):
        c.eval("window.player=q('#job-review-detail video');player.currentTime=1.1")
        fill("#job-review-note", NOTE)
        approve = '[data-jsign=approved][data-anchor=artifact]'
        assert c.eval(f"q('{approve}').disabled")
        c.eval("qa('#job-review-detail [data-check][data-state=pass]').forEach(b=>b.click())")
        wait(f"visible(q('{approve}')) && !q('#job-review-detail [data-check][data-state=pass]:not(.primary)')", "清单逐项保存")
        assert c.eval("player.isConnected && player.currentTime===1.1 && q('#job-review-note').value") == NOTE
        screen(stem + "-10-checklist")
        click(approve)
        wait(f"""!!q('[data-export-composition="{cid}"]') &&
            q('#job-review-detail .cr-head').innerText.includes('整条已通过')""", "整条已签字")
        assert c.eval("signBody.base_version") == review["base_version"]
        assert api(f"/api/jobs/{jid}/review")["signatures"][0]["note"] == NOTE
        screen(stem + "-11-signed")
        click("[data-return-composition]")
        wait(f"""!!q('[data-composition-id="{cid}"] [data-export-composition]')""", "回到已签版本")
        download("[data-export-composition]", "zip", stem)
        download("[data-download-composition]", "mp4", stem)
        detail = api(f"/api/compositions/{cid}")
        return verify_export(output, stem, detail, text, media, replacements)

    def check_rework(issue):
        """真实替换片复核后签出新版。色条模式只验证重开，不交付。"""
        import subprocess

        selected = (6, 7, 8, 10)
        issue_id = issue["id"]
        work = f"/api/episodes/{eid}/issue-work"
        card = f'[data-iw-item="{issue_id}"]'
        if production_queue:
            from_queue("issues", "04-returned")
            assert c.eval("!!q('[data-task-group=returned]') && !q('[data-task-group=sign]')")
        else:
            click("#review-issue-work")
        wait(f"visible(q('{card} [data-iw-dispatch]'))", "本集待派发")
        targets = api(work)["items"][0]["targets"]
        assert [t["seq"] for t in targets if t["suggested"]] == [6]
        assert [t["seq"] for t in targets] == list(range(1, 11))
        for seq in selected[1:]:
            click(f'[data-iw-shot="{targets[seq-1]["shot_id"]}"]')
        assert c.eval("qa('[data-iw-shot]:checked').length") == len(selected)
        screen("13-rework-scope")
        double_click("[data-iw-dispatch]")
        wait(f"q('{card}')?.dataset.state==='dispatched'", "四镜已派发")
        screen("14-rework-targets")
        replacements = {}
        with tempfile.TemporaryDirectory() as folder:
            for seq in selected:
                target = targets[seq-1]
                sid = target["shot_id"]
                click(f'[data-iw-open="{sid}"]')
                wait(f"q('#sw-review-target')?.dataset.reviewJob==='{target['job_id']}' && "
                     "visible(q('#sw-issue-work [data-iw-import]'))", "定位原镜头")
                if seq == 6:
                    screen("15-rework-workbench")
                if repair_media:
                    path = repair_media / f"{seq:02d}.mp4"
                else:
                    path = Path(folder) / f"test-pattern-{seq}.mp4"
                    # 各镜使用不同亮度的测试色条，不冒充已修正的创作画面。
                    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "smptebars=s=640x352:r=16",
                                    "-vf", f"eq=brightness={-seq/100}", "-frames:v", "81" if seq == 6 else "65",
                                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
                click("[data-iw-import]")
                choose("#sw-media-file", path)
                wait("visible(q('#sw-media-submit')) && q('#sw-media-preview video')?.readyState>=2", "替换片预览")
                click("#sw-media-submit")
                wait(f"q('#sw-media-modal')?.hidden && +q('#sw-review-target')?.dataset.reviewJob>{jid}"
                     " && q('#sw-review-target video')?.readyState>=2 && !!q('#sw-checks [data-check]')", "替换片待审")
                new_id = c.eval("+q('#sw-review-target').dataset.reviewJob")
                assert not api(f"/api/jobs/{new_id}/review")["signatures"]
                approve_shot(sid, new_id, seq)
                replacements[seq] = new_id
                click("#sw-back")
                state = "compose" if seq == selected[-1] else "dispatched"
                wait(f"q('{card}')?.dataset.state==='{state}'", f"第 {seq} 镜返回原问题")
                result, = api(work)["items"]
                assert not result["verification"] and not result["issue"]["resolved_at"]
                assert sum(bool(t["candidate"] and t["candidate"]["approved"]) for t in result["targets"]) == len(replacements)
        screen("16-rework-compose")
        c.eval(f"""(() => {{
          const send = window.fetch;
          let fail = true;
          window.fetch = async (input, init) => {{
            const url = new URL(input.url || input, location.href);
            if (fail && url.pathname.endsWith('/compositions/{cid}')) {{
              fail = false;
              throw new TypeError('模拟原版读取中断');
            }}
            return send(input, init);
          }};
        }})()""")
        click("[data-iw-compose]")
        wait("visible(q('[data-cp-load-error] button'))", "原版读取失败可以重试")
        click("[data-cp-load-error] button")
        wait("visible(q('[data-cp-ok]')) && q('#cp-ep').disabled && !q('#cp-pre').innerText.includes('正在检查')",
             "按原版发起")
        assert c.eval("[+q('#cp-ep').value,+q('#cp-fps').value,q('#cp-res').value]") == [eid, 16, "original"]
        assert c.eval("""[+q('[data-cp-gain=dialogue]').value,+q('[data-cp-gain=music]').value]""") == [2, -3], "混音继承"
        if repair_media:
            click("[data-cp-cancel]")
            wait(f"q('{card}[open]')?.dataset.state==='compose'", "取消后返回原问题")
            assert len(api(f"{uri}/compositions")) == 1
            assert c.eval("!q('#cp-ep').disabled && !q('#cp-mode').disabled && q('#cp-res').value!=='original'")
            click("[data-iw-compose]")
            wait("visible(q('[data-cp-ok]')) && q('#cp-ep').disabled && !q('#cp-pre').innerText.includes('正在检查')",
                 "重新打开返工合成")
        screen("16a-settings")
        c.eval("""(() => {
          const send = window.fetch;
          window.composeCount = 0;
          window.fetch = async (input, init) => {
            const url = new URL(input.url || input, location.href);
            if (url.pathname.endsWith('/compositions')) {
              if (url.searchParams.has('request_key')) {
                if (window.simulateMissing) return new Response('[]', {headers:{'Content-Type':'application/json'}});
                throw new TypeError('模拟查回中断');
              }
              if (init?.method === 'POST') {
                window.composeCount++;
                const response = await send(input, init);
                if (!response.ok) return response;
                throw new TypeError('模拟提交成功后断线');
              }
            }
            return send(input, init);
          };
        })()""")
        double_click("[data-cp-ok]")
        wait("q('[data-receipt-status]')?.textContent.includes('读取提交结果失败') && visible(q('[data-cp-recover]'))",
             "未收回执时只读查询")
        assert c.eval("window.composeCount === 1 && q('[data-new-comp]').disabled")
        assert c.eval("q('[data-cp-dismiss]').hidden"), "断网时不能按过期列表放弃查找"
        screen("16b-recovery")
        c.eval("window.simulateMissing=true")
        click("[data-cp-recover]")
        wait("visible(q('[data-cp-dismiss]')) && q('[data-new-comp]').disabled", "明确查空后才可手动放弃")
        assert c.eval("window.composeCount===1")
        visit("composition")
        wait("visible(q('[data-cp-recover]')) && q('[data-cp-dismiss]').hidden", "刷新后保留请求号")
        click("[data-cp-recover]")
        wait("!!q('.cp-detail[data-status=queued]') && q('[data-cp-receipt]').hidden", "新成片已排队")
        comp, original = api(f"{uri}/compositions")
        new_id = comp["job_id"]
        assert original["job_id"] == jid and worker.run_once("journey-rework") == new_id
        wait(f"""!!q('[data-review-composition="{new_id}"]') && q('.cp-video')?.readyState>=2""", "新版可复核", 20)
        detail = api(f"/api/compositions/{comp['id']}")
        fresh = detail["timeline"]["shots"]
        assert detail["timeline"]["rework"]["issue_id"] == issue_id
        assert detail["params"]["audio_gains_db"] == metrics["composition"]["params"]["audio_gains_db"]
        assert c.eval("+q('#cp-production-cost').dataset.version") == comp["id"], "费用锁定完成版"
        assert [s["video"]["job_id"] for s in fresh] == [replacements.get(s["shot"], s["job"]) for s in signed]
        if repair_media:
            wait("q('[data-cut-other]')?.options.length===2", "两版可对照")
            fill("[data-cut-other]", cid, "change")
            wait("q('[data-cut-summary]')?.innerText.includes('4 镜变化 · 时长不变')", "仅四镜换片")
            assert set(c.eval("qa('[data-diff-shot]').map(el=>+el.dataset.diffShot)")) == {
                targets[seq - 1]["shot_id"] for seq in selected}
            c.eval("q('[data-cut-compare]').scrollIntoView({block:'center'})")
            screen("16c-versions")
            start = issue["start_ms"] / 1000
            stop = start + .65
            c.eval(f"q('.cp-video').muted=true;q('.cp-video').currentTime={start}")
            click("[data-cp-mark]")
            c.eval(f"q('.cp-video').currentTime={stop}")
            click("[data-cp-mark]")
            click("[data-cp-replay]")
            wait("!q('.cp-video').paused", "区间回放")
            wait(f"q('.cp-video').paused && Math.abs(q('.cp-video').currentTime-{stop})<.02", "区间终点")
            for target_id in (cid, comp["id"]):
                click(f'[data-open-comp="{target_id}"]')
                wait(f"q('[data-composition-id]')?.dataset.compositionId==='{target_id}' && q('[data-cp-replay]').hidden"
                     f" && Math.abs(q('.cp-video').currentTime-{stop})<.02", "切版保留时间和重置区间")
        click("[data-cp-issue]")
        click("[data-iw-compare]")
        wait("qa('.iw-compare video').length===2 && qa('.iw-compare video').every(v=>!v.seeking && v.readyState>=2)"
             " && !q('[data-iw-verify]').disabled", "新旧成片复核")
        times = c.eval("qa('.iw-compare video').map(v=>Math.round(v.currentTime*1000))")
        assert times[0] == issue["start_ms"] and abs(times[1] - times[0]) < 100
        time.sleep(.35)
        screen("17-rework-verify")
        click("[data-iw-verify]")
        wait(f"q('{card}')?.dataset.state==='resolved'", "问题已解决")
        resolved = api(work)["items"][0]["issue"]
        assert resolved["verified_job_id"] == new_id
        assert not api(f"/api/jobs/{new_id}/review")["signatures"]
        assert api(f"/api/jobs/{jid}/review")["signatures"][0]["decision"] == "returned"
        screen("18-rework-confirmed")
        if repair_media:
            click("[data-iw-close]")
            click(f'[data-review-composition="{new_id}"]')
            wait("q('#job-review-detail video')?.readyState>=2 && !!q('#job-review-detail [data-check]')", "新版送审")
            assert c.eval("!q('[data-export-composition]')")
            proof = approve_delivery(comp["id"], new_id, api(f"/api/jobs/{new_id}/review"), "delivery",
                                     {seq: repair_media / f"{seq:02d}.mp4" for seq in selected})
            assert api(work)["items"][0]["issue"]["verified_job_id"] == new_id
            assert api(f"/api/jobs/{jid}/review")["signatures"][0]["decision"] == "returned"
            assert api(f"/api/jobs/{new_id}/review")["signatures"][0]["decision"] == "approved"
            assert len(api(f"{uri}/compositions")) == 2
            proof["comparison"] = compare_rain_delivery(output, detail, selected)
            impact = api(f"/api/episodes/{eid}/change-impact")
            assert impact["baseline"]["id"] == comp["id"] and not any(i["edits"] for i in impact["items"])
            assert api(f"/api/shots/{rows[0]['id']}/workbench")["videos"]["adopted"]
            costs = check_costs(replacements, targets) if cost_report else None
            return {"jobs": replacements, "times_ms": times, "proof_job_id": new_id, "verified": resolved,
                    "reopened": False, "delivery": proof, "costs": costs, "composition": detail, "baseline": impact["baseline"]}
        click("[data-iw-reopen]")
        wait(f"q('{card}')?.dataset.state==='verify'", "重新打开测试问题")
        assert not api(work)["items"][0]["issue"]["resolved_at"]
        print("通过 · 已派发并替换四镜，保留其他六镜，复核后重开，原片仍退回，新片仍未签字", flush=True)
        return {"test_media": "smptebars", "jobs": replacements, "times_ms": times,
                "proof_job_id": new_id, "verified": resolved, "reopened": True}

    def check_costs(replacements, targets):
        click("#cp-production-cost")
        wait("visible(q('#pcost-open'))", "费用版本")
        costs = check_cost_report(c, lambda: api(f"/api/episodes/{eid}/production-cost"), click, wait, choose,
                                  cost_report, used=RAIN_USED, total="0.197552", count=9,
                                  jobs={targets[n-1]["shot_id"]: job for n, job in replacements.items()})["summary"]
        assert costs["times"]["execution_us"]["sum"] == 450_118_000
        screen("19-cost")
        click("#pcost-close")
        return costs

    def check_continuity(asset_name, review, timeline):
        """《雨夜旧码头》已人工核对的道具问题，只在本次隔离库预填并提交。"""
        asset, = [a for a in api(f"{uri}/assets") if a["name"] == asset_name]
        group = str(asset["id"])
        shots = {s["seq"]: s for s in timeline["shots"]}
        issue_url = f"/api/jobs/{jid}/review-issues"
        assert not review["signatures"] and not api(issue_url)["items"]

        def change(selector, value):
            c.eval(f"""(() => {{
                const select = q('{selector}');
                select.value = {json.dumps(value)};
                select.dispatchEvent(new Event('change', {{bubbles:true}}));
            }})()""")

        def pair(left, right):
            wait(f"""q('#ct-pair')?.selectedOptions[0]?.textContent.includes('第 {left} 镜 → 第 {right} 镜') &&
                qa('.ct-screen img').length===2 && qa('.ct-screen img').every((img,i)=>
                    img.complete && img.naturalWidth>0 && img.alt.includes('第 '+[{left},{right}][i]+' 镜'))""",
                 f"第 {left} 镜与第 {right} 镜对照画面", 20)
            times = c.eval("qa('.ct-frames output').map(el=>Math.round(parseFloat(el.textContent)*1000))")
            for seq, ms in zip((left, right), times, strict=True):
                shot = shots[seq]
                assert shot["start_ms"] <= ms < shot["start_ms"] + shot["duration_ms"], (seq, ms)
            return times

        click("#job-review-detail [data-continuity]")
        wait("!!q('#ct-group') && !!q('#job-review-detail .ri-count')?.textContent", "连续性分组与画面问题")
        assert c.eval(f"""qa('#ct-group option').some(o=>o.value==={json.dumps(group)} &&
            o.textContent.includes({json.dumps(asset_name)}))"""), asset_name
        change("#ct-group", group)
        track = pair(6, 10)
        assert c.eval("q('.ct-info').textContent.includes('相隔 3 镜')")
        screen("09a-continuity")
        bridge = c.eval("qa('#ct-bridge option').filter(o=>o.value).map(o=>o.value)")
        assert len(bridge) == 4, bridge
        change("#ct-bridge", bridge[1])
        cut = pair(7, 8)
        screen("09b-bridge")
        click("[data-ct-back]")
        assert c.eval("q('#ct-group').value") == group
        assert pair(6, 10) == track
        click('[data-ct-side="left"] [data-ct-issue]')
        wait(f"""visible(q('#job-review-detail .ri-layer')) && q('#job-review-detail video').paused &&
            !q('#job-review-detail video').seeking &&
            Math.round(q('#job-review-detail video').currentTime*1000)==={track[0]} &&
            Math.round(q('.ri-editor [name=start]').valueAsNumber*1000)==={track[0]}""", "第 6 镜标注起点")
        prefix = c.eval("q('.ri-editor textarea').value")
        assert asset_name in prefix and "第 6 镜 → 第 10 镜" in prefix, prefix
        assert not api(issue_url)["items"]
        # 第 6 镜中帧，男子肩头红色裸琴在原画面约 (55%, 23%)。排除 contain 留出的黑边。
        x, y = c.eval("""(() => {
            const video=q('#job-review-detail video');
            video.scrollIntoView({block:'center',behavior:'instant'});
            const b=video.getBoundingClientRect(), k=Math.min(b.width/video.videoWidth,b.height/video.videoHeight);
            return [b.left+b.width/2+.05*k*video.videoWidth, b.top+b.height/2-.27*k*video.videoHeight];
        })()""")
        for action in ("mousePressed", "mouseReleased"):
            c.cmd("Input.dispatchMouseEvent", type=action, x=x, y=y, button="left", clickCount=1)
        wait("visible(q('#job-review-detail .ri-pin'))", "第 6 镜肩头道具定位")
        note = prefix.rstrip() + " 肩上露出红色裸琴，请统一第 6 至 8 镜的黑色长条琴盒和第 10 镜的搭扣。"
        fill(".ri-editor textarea", note)
        click(".ri-editor [type=submit]")
        wait("visible(q('#job-review-detail [data-ri-locate]'))", "保存成片画面问题")
        issue, = api(issue_url)["items"]
        assert issue["current"] and issue["job_id"] == jid and issue["base_version"] == review["base_version"]
        assert issue["start_ms"] == track[0] and issue["note"] == note
        assert abs(issue["x"] - .55) < .01 and abs(issue["y"] - .23) < .01, issue
        assert not api(f"/api/jobs/{jid}/review")["signatures"]
        click("#job-review-detail [data-ri-locate]")
        wait("visible(q('#job-review-detail .ri-pin')) && !q('#job-review-detail video').seeking", "回看标注")
        screen("09c-issue")
        click("#job-review-detail [data-ri-back]")
        click("#job-review-detail .ri-panel summary")
        wait("!q('#job-review-detail .ri-panel').open && q('#job-review-detail video').controls", "返回整集审核")
        print("已核对跨镜道具", asset_name, "取帧毫秒", track, cut, "问题", issue["id"], flush=True)
        return {"asset": asset_name, "asset_id": asset["id"], "track_ms": track, "bridge_ms": cut, "issue": issue}

    data = json.loads(plan.read_text(encoding="utf-8-sig"))
    count = len(data["shots"])
    n_assets = sum(len(data[k]) for k in ("characters", "props", "scenes"))
    n_lines = sum(len(row.get("dialogue", [])) for row in data["shots"])
    assert count and n_lines and n_assets
    pid = bc.api("/api/projects", token, "POST", {"name": novel.stem + " · 流程验收"})["id"]
    uri = f"/api/projects/{pid}"
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
    bc.viewport(c, 1440, 960)
    eid = None
    for tab, path in enumerate((novel, script)):
        visit(f"writing/{tab}")
        click("#doc-import")
        choose("#nd-file-input", path)
        wait("!q('#nd-save').disabled && q('#nd-title').value && q('#nd-body').value", "读取原稿")
        if tab == 0:
            fill("#nd-episode-title", script.stem)
            screen("01-source")
        else:
            assert int(c.eval("q('#nd-target-episode').value")) == eid
        click("#nd-save")
        wait("visible(q('#doc-text')) && !visible(q('#nd-save'))", "进入编辑器")
        assert c.eval("q('#doc-text').value").rstrip() == path.read_text(encoding="utf-8-sig").rstrip()
        episode, = api(f"{uri}/episodes")
        eid = episode["id"]
        assert episode["title"] == script.stem and api("/api/context")["episode_id"] == eid
    docs = api(f"{uri}/documents")
    assert {d["kind"] for d in docs} == {"novel", "script"} and all(d["episode_id"] == eid for d in docs)
    screen("02-script")
    click("#doc-extract")
    choose("#ex-file", plan)
    click("[data-ex-kind=shot]")
    click("#ex-batch-assets summary")
    click("#ex-asset-all")
    click("#ex-dialogue")
    assert c.eval("qa('.ex-shot-chk:checked').length") == count
    assert c.eval("qa('.ex-asset-chk:checked').length") == n_assets
    screen("03-plan")
    double_click("#ex-import-shots")
    wait("visible(q('#ex-goto-shots'))", "候选入库")
    print(c.eval("q('#ex-import-note').textContent"), flush=True)
    click("#ex-goto-shots")
    wait("location.hash==='#writing/2' && !!q('[data-shot-wb]')", "进入当集分镜")
    rows = api(f"/api/episodes/{eid}/shots")
    assert len(rows) == count
    assert len(api(f"{uri}/assets")) == n_assets
    bindings = sum(len(row["asset_ids"]) for row in rows)
    print("引用数", bindings, flush=True)
    screen("04-shots")
    if batch_media:
        click("#shot-batch-media")
        wait("q('#bm-dir')?.webkitdirectory", "选择素材目录")
        bc.choose_files(c, "#bm-dir", [media])
        wait("visible(q('#bm-submit'))", "匹配完成", max(30, count * 2))
        sequences = batch_values("qa('[data-bm-pick]:checked').map(b=>+b.closest('article').dataset.seq)")
        assert sequences == [s["seq"] for s in rows], ("按镜号匹配", sequences)
        screen("04a-match")
        double_click("#bm-submit")
        wait("!q('#bm-body').inert && visible(q('[data-bm-review]'))",
             "所有视频均可逐镜送审", max(30, count * 10))
        review_jobs = batch_values("qa('[data-bm-review]').map(b=>+b.dataset.bmReview)")
        assert len(review_jobs) == count, review_jobs
        screen("04b-result")
        click("[data-bm-review]")
    else:
        click(f'[data-shot-wb="{rows[0]["id"]}"]')
    signed = []
    for i, row in enumerate(rows, 1):
        sid = row["id"]
        wait(f"!!q('[data-jump=\"{sid}\"][aria-current=step]')", "镜号")
        path = media / f"{row['seq']:02d}.mp4"
        if not batch_media:
            click("#sw-import-media")
            choose("#sw-media-file", path)
            wait("visible(q('#sw-media-submit')) && q('#sw-media-preview video')?.readyState>=2", "本地预览")
            if i == 2:
                screen("05-media")
            click("#sw-media-submit")
            wait("q('#sw-media-modal').hidden", "导入成功")
        job, = jobs.list([pid], capability="video", shot_id=sid)
        job_id = job["id"]
        if batch_media:
            assert job_id == review_jobs[i - 1], (sid, job_id, review_jobs)
            assert job["idempotency_key"].startswith("shot-batch:"), job_id
        params = json.loads(job["params_json"])
        digest = file_digest(path)
        assert params["filename"] == path.name and params["sha256"] == digest, (sid, path, params)
        wait(f"""q('#sw-review-target')?.dataset.reviewJob==='{job_id}' &&
            q('#sw-review-target video')?.readyState>=2""", "新镜头视频就绪")
        assert c.eval(f"q('#sw-review-version').selectedOptions[0].textContent.includes('{path.name}')")
        assert job["shot_id"] == sid and not api(f"/api/jobs/{job_id}/review")["signatures"]
        codes = approve_shot(sid, job_id, i)
        if repair_media and i == 1:
            click("[data-panel=preview]")
            click("[data-open-cut]")
            click("[data-adopt]")
            wait(f"q('[data-cut-status]').innerText.includes('已采用 #{job_id}')", "手动采用首镜")
            screen("05-adopt")
            click("#sw-ab-close")
            wait("visible(q('[data-cut-clear]'))", "关闭比较后刷新采用关系")
        signed.append({"shot": row["seq"], "job": job_id, "checks": codes, "sha256": digest})
        print("已核对镜头", i, job_id, flush=True)
        if i < count:
            click("[data-step=next]")

    def upload(clip, file):
        selector = f'[data-audio-upload="{clip["id"]}"]'
        choose(selector, file)
        wait(f"""!q('{selector}') && !!q('[data-audio-del="{clip["id"]}"]')?.closest('tr').querySelector('audio')""",
             f"导入 {file.name}")

    if production_queue:
        from_queue("audio", "01-audio", via_back=False)
    else:
        click("#sw-episode-audio")
    wait(f"qa('[data-audio-upload]').length==={n_lines}", "台词草稿与镜号")
    voices = sorted(api(f"{uri}/audio-clips"), key=lambda row: row["id"])
    assert len(voices) == n_lines
    first = voices[0]
    assert c.eval("qa('[data-audio-edit]').map(b=>+b.dataset.audioEdit)") == [row["id"] for row in voices]
    click(f'[data-audio-edit="{first["id"]}"]')
    wait("visible(q('#audio-edit-speaker'))", "说话人可修订")
    assert c.eval("q('#audio-edit-speaker').value") == first["speaker"]
    assert c.eval("q('#audio-edit-text').value") == first["text"]
    click("#audio-edit-cancel")
    order = Counter()
    for clip in voices:
        seq = clip["shot_seq"]
        assert clip["job_id"] is None and clip["episode_id"] == eid
        print(seq, clip["speaker"], clip["text"], flush=True)
        upload(clip, media / f"{seq:02d}_{order[seq]:03d}.wav")
        order[seq] += 1
    wait(f"qa('audio').filter(a=>a.duration>0).length==={min(12, n_lines)}", "录音可读取时长")
    screen("07-voices")
    for tab, kind, name in ((1, "music", "配乐"), (3, "sfx", "环境与动作")):
        click(f'.audio-tabs [data-sub="{tab}"]')
        wait(f"q('#audio-kind')?.value==='{kind}' && +q('#audio-ep').value==={eid}", "当前集音频")
        assert c.eval("q('#audio-shot').value") == ""
        fill("#audio-text", f"{script.stem} · {name}")
        click("#audio-add")
        wait("!!q('[data-audio-upload]')", "新音频")
        clip, = [row for row in api(f"{uri}/audio-clips") if row["kind"] == kind]
        assert clip["episode_id"] == eid and clip["shot_id"] is None
        upload(clip, media / f"{kind}.wav")
    if production_queue:
        from_queue("compose", "02-compose")
        wait("visible(q('#cp-modal')) && q('#cp-mode').value==='standard'", "直达正式成片预检")
    else:
        click("#audio-compose")
        click("[data-new-comp]")
    wait("!!q('#cp-pre') && !q('#cp-pre').innerText.includes('正在检查')", "预检")
    assert c.eval("+q('#cp-ep').value") == eid
    fill("#cp-fps", "16", "change")
    fill('[data-cp-gain="dialogue"]', "2")
    fill('[data-cp-gain="music"]', "-3")
    click("#cp-sub-auto")
    download("#cp-sub-download", "srt")
    text = (output / "review.srt").read_text(encoding="utf-8-sig")
    assert all(voice["text"] in text for voice in voices)
    assert text.count(" --> ") == len(order)
    print(text, flush=True)
    screen("08-compose")
    click("[data-cp-ok]")
    wait("!!q('.cp-detail[data-status=queued]')", "作业排队")
    comp, = api(f"{uri}/compositions")
    cid, jid = comp["id"], comp["job_id"]
    assert worker.run_once("production-journey") == jid
    print("FFmpeg", jobs.get(jid)["status"], jobs.get(jid)["error_message"], flush=True)
    wait(f"""!!q('[data-review-composition="{jid}"]') && q('.cp-video')?.readyState>=2""", "可直接送审", 20)
    screen("09-preview")
    if production_queue:
        from_queue("sign", "03-sign")
    else:
        click(f'[data-review-composition="{jid}"]')
    wait(f"location.hash==='#review/1/a{jid}' && q('#job-review-detail video')?.readyState>=2", "成片送审")
    assert c.eval("!q('[data-export-composition]')")
    wait("q('#job-review-detail').innerText.includes('跨镜连续性')", "整集清单")
    review = api(f"/api/jobs/{jid}/review")
    if continuity_asset:
        continuity = check_continuity(continuity_asset, review, api(f"/api/compositions/{cid}")["timeline"])
    first = approve_delivery(cid, jid, review, "review", {})
    if return_note:
        click(f'[data-review-composition="{jid}"]')
        wait("q('#job-review-detail video')?.readyState>=2 && visible(q('#job-review-note'))", "复审同一成片")
        selector = '[data-check="content.subject_consistency"][data-state=issue]'
        click(selector)
        wait(f"q('{selector}').classList.contains('primary')", "复审发现连续性问题")
        fill("#job-review-note", return_note)
        click("[data-jsign=returned][data-anchor=artifact]")
        wait("q('#job-review-detail .cr-head')?.innerText.includes('已退回') && !q('[data-export-composition]')",
             "退回后不再显示审核通过入口")
        verdict = api(f"/api/jobs/{jid}/review")["signatures"][0]
        assert verdict["note"] == return_note and verdict["decision"] == "returned"
        screen("12-returned")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    metrics = {"export": first, "return_note": return_note, "shots": signed, "links": bindings, "voices": len(voices), "assets": n_assets,
               "composition": api(f"/api/compositions/{cid}"),
               "sha256": first["sha256"]}
    if continuity_asset:
        metrics["continuity"] = continuity
    if rework:
        metrics["rework"] = check_rework(continuity["issue"])
        assert not c.eval("window.__errs")
    assert metrics["composition"]["sha256"] == metrics["sha256"]
    assert metrics["composition"]["audio_count"] == n_lines + 2
    (output / "journey.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
    final = metrics.get("rework", {}).get("delivery", first)
    if production_queue and repair_media:
        visit("production")
        wait("!!q('[data-plan-delivery]') && !q('.pt-filters [role=status]').innerText.includes('正在')", "交付入口")
        assert not c.eval("q('[data-task-group=issues], [data-task-group=sign], [data-task-group=returned]')")
        assert c.eval("""q('[data-lead]').dataset.lead==='delivered' &&
             q('[data-plan-filter=action]').innerText.trim()==='待处理 0'"""), "已签交付版无重复催办"
        assert c.eval("q('[data-plan-stage=audio]').closest('tr').innerText.includes('4／4')")
        screen("todo-05-delivered")
        click("[data-plan-delivery]")
        wait(f"""!!q('[data-export-composition="{metrics["rework"]["composition"]["id"]}"]')""", "交付成片当版")
        current_id = metrics["rework"]["composition"]["id"]
        click("[data-quality-open]")
        wait("visible(q('[data-dq-run]'))", "只读取本版质检状态")
        assert api(f"/api/compositions/{current_id}/quality")["report"] is None
        double_click("[data-dq-run]")
        wait("visible(q('[data-dq-download]'))", "完成逐帧质检", 55)
        result = api(f"/api/compositions/{current_id}/quality")
        assert result["sha256"] == final["sha256"]
        report = result["report"]
        assert not report["errors"] and report["metrics"]["decoded_frames"] > 0
        assert report["metrics"]["has_audio"] and "av_end_ms" in report["metrics"]
        assert c.eval("qa('[data-dq-section]').length===6 && !window.__errs.length")
        (output / "quality.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        screen("todo-06-quality")
        print("通过 · 交付质检", report["metrics"], report["warnings"], flush=True)
        if feedback_replay:
            from journey_feedback import check_feedback
            check_feedback(c, token, output, feedback_replay, cid, current_id, wait, click, screen)
            if sample_replay:
                from journey_feedback import check_samples
                check_samples(c, token, output, feedback_replay, sample_replay, cid, current_id, wait, click, screen)
        if visual_port:
            from journey_visual import check_visual
            check_visual(c, token, output, current_id, cid, first, visual_port, visual_model, visual_references,
                         wait, click, fill, screen, visual_regions)
    print("通过 · 已核验整条签字和导出", final["sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("novel", "script", "plan", "media", "output"):
        parser.add_argument("--" + field, required=True, type=Path)
    parser.add_argument("--production-queue", action="store_true", help="从制作待办进入配音、预检、成片审核和问题返工")
    parser.add_argument("--batch-media", action="store_true", help="按镜号批量匹配 --media 目录下的 MP4，再逐镜审核")
    parser.add_argument("--continuity-asset", help="《雨夜旧码头》专用。追踪黑色长条琴盒并在第 6 镜保存问题")
    parser.add_argument("--return-note", help="验完导出后在隔离库中标记跨镜连续性问题并退回")
    parser.add_argument("--rework", action="store_true", help="《雨夜旧码头》专用。隔离库用测试色条替换四镜，验证复核与重开")
    parser.add_argument("--repair-media", type=Path, help="替换 06/07/08/10.mp4，复核后正式走新版签出")
    parser.add_argument("--cost-report", type=Path, help="《雨夜旧码头》原云端记录 cost.json，复核九笔与四镜采用")
    parser.add_argument("--mutation", choices=MUTATIONS, help="仅在临时前端中破坏指定行为，验证断言能捕获")
    parser.add_argument("--sample-replay", type=Path, help="同时验收已补齐四帧的样本库，传策略评估输出目录")
    parser.add_argument("--feedback-replay", type=Path, help="《雨夜旧码头》临时库使用历史回执验收反馈，传 deliverables 目录")
    parser.add_argument("--visual-port", type=int, help="可选，仅使用 127.0.0.1 指定端口的 Ollama")
    parser.add_argument("--visual-model", help="与 --visual-port 同用，精确指定已安装的模型名")
    parser.add_argument("--visual-references", type=Path, help="用返工的 refs 目录内 07.png 和 10.png 跑同帧对照")
    parser.add_argument("--visual-regions", nargs="?", const="all", choices=("all", "prop", "adaptive"),
                        help="与 --visual-references 同用，检查两帧整图和局部。prop 单测道具，adaptive 仅按需补查道具")
    args = parser.parse_args()
    if args.sample_replay and not args.feedback_replay:
        parser.error("样本验收需要 --feedback-replay")
    if args.feedback_replay and (args.visual_port or not args.production_queue or not args.repair_media):
        parser.error("反馈回放需要 --production-queue 和 --repair-media，不能同时启动模型")
    if args.visual_regions and not args.visual_references:
        parser.error("局部对照需提供 --visual-references")
    if args.visual_references and not args.visual_port:
        parser.error("--visual-references 需与本机视觉检查参数同用")
    if (args.visual_port is not None or args.visual_model) and not (
            args.production_queue and args.repair_media and args.visual_port and args.visual_model):
        parser.error("本机视觉检查需同时提供交付待办、返工素材、端口及模型名")
    mutation = MUTATIONS.get(vars(args).pop("mutation"))
    if (mutation or args.repair_media) and not args.rework:
        parser.error("--mutation、--repair-media 均需 --rework")
    if args.cost_report and not args.repair_media:
        parser.error("--cost-report 需 --repair-media")
    if args.rework and not (args.continuity_asset and args.return_note):
        parser.error("--rework 需同时提供 --continuity-asset 和 --return-note")
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error("请使用空的输出目录，以免覆盖以前的验收。")
    recorder = bc.SIGN_RECORDER + "localStorage.setItem('fv.theme', 'day');"
    context = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext()
    with context as frontend, bc.isolated_browser(recorder, frontend=frontend) as (c, token):
        try:
            check(c, token, **vars(args))
        except AssertionError as exc:
            if not mutation or mutation[3] not in str(exc):
                raise
            print("已拦截临时变异", mutation[3])
        else:
            assert not mutation, "变异未检出"
