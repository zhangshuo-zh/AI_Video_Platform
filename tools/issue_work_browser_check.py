"""隔离浏览器与本机 FFmpeg，验证派发、来源镜头、草稿、多镜替换和当版人工复核。"""
import argparse
from pathlib import Path

import production_browser_check as bc
from nav_keyboard_browser_check import press

RECORDER = bc.FORM_RECORDER + r"""
window.patches = [];
const send = window.fetch;
window.fetch = (input, init) => {
  const path = new URL(input.url || input, location.href).pathname;
  if (init?.method==='PATCH' && path.includes('/review-issues/')) {
    window.patches.push({path, body:JSON.parse(init.body)});
  }
  if (window.changeRevision && path.endsWith('/issue-work')) {
    return send(input,init).then(async response=>{
      const data=await response.json();
      for(const item of data.items) item.issue.revision++;
      return Response.json(data);
    });
  }
  return send(input, init);
};
window.pixels = () => qa('.iw-compare video').map(video=>{
  const ctx=document.createElement('canvas').getContext('2d');
  ctx.drawImage(video,0,0,1,1);
  return Array.from(ctx.getImageData(0,0,1,1).data).slice(0,3);
});
"""
MUTATIONS = {
    "pinned": ("studio/replacement.js", "if (b.job_id !== c.job_id)", "if (false)", "识别已签候选与工作版冲突"),
    "scope": ("issue-work-view.js", "t.suggested ? 'checked' : ''", "t.available ? 'checked' : ''",
              "按问题时间推荐镜头"),
    "resolve": ("review-issues.js", "!item.dispatched || item.resolved_at ? `<button",
                "true ? `<button", "已派发不可直接解决"),
    "partial": ("issue-work-view.js", "targets.every(t => t.available && t.candidate?.approved)",
                "targets.some(t => t.available && t.candidate?.approved)", "漏换一镜不可合成或复核"),
    "version": ("issue-compare.js", "api.jobArtifactUrl(sources[i].job_id", "api.jobArtifactUrl(sources[0].job_id",
                "复核只对照原版和完整替换版"),
}

NOTE = "前两镜统一为黄色伞面，保留铜扣。"


def check(c, token, out):
    import worker
    from tests.test_m3_features import _make_approved_video

    def api(path, method="GET", body=None):
        return bc.api(path, token, method, body)

    def create(path, **fields):
        return api(path, "POST", fields)["id"]

    def wait(expr, name):
        assert bc.wait_for(c, expr, timeout=10) is True, (name, c.eval("""[
          location.hash,window.__errs,q('.iw-dialog')?.innerText.slice(-600),
          q('.ri-message')?.innerText, q('#jm-error')?.innerText, q('.toast')?.innerText,
          qa('.iw-dialog *').filter(e=>e.scrollWidth>e.clientWidth+1 && e.clientWidth)
            .map(e=>[e.className,e.clientWidth,e.scrollWidth]).slice(0,6)]"""))

    def click(sel):
        wait(f"visible(q('{sel}'))", sel)
        c.eval(f"q('{sel}').click()")

    def screen(name, width=1440):
        bc.viewport(c, width, 820 if width == 390 else 960)
        wait("""[q('.iw-dialog .modal-box'),q('.iw-dialog .modal-body'),...qa('.iw-dialog [data-iw-item]')]
             .every(box=>box.scrollWidth<=box.clientWidth+1 && box.getBoundingClientRect().right<=innerWidth+1)
             && visible(q('.iw-dialog [data-iw-close]'))""", f"{width} 像素无裁切")
        bc.capture(c, out, name, 1200 if name == "issue-work-compare" else 360)

    def review(jid):
        return api(f"/api/jobs/{jid}/review")

    def issue(jid, note, start_ms, *, sound=False):
        position = {"subject": "sync", "end_ms": start_ms + 300} if sound else {"x": .33, "y": .46}
        row, = api(f"/api/jobs/{jid}/review-issues", "POST", {
            "base_version": review(jid)["base_version"], "artifact_index": 0,
            "start_ms": start_ms, **position, "note": note})["items"]
        return row["id"]

    def progress(issue_id):
        rows = api(f"/api/episodes/{eid}/issue-work")["items"]
        row, = [item for item in rows if item["issue"]["id"] == issue_id]
        return row

    timelines = {}

    def compose(expected):
        data = api(f"/api/projects/{pid}/compositions", "POST", {"episode_id": eid, "fps": 24})
        assert worker.run_once("issue-work") == data["job_id"]
        comp = api(f"/api/compositions/{data['id']}")
        assert comp["status"] == "succeeded", comp.get("error_message")
        timelines[comp["job_id"]] = comp["timeline"]["shots"]
        assert [s["video"]["job_id"] for s in timelines[comp["job_id"]]] == list(expected)
        return comp["job_id"]

    def open_review(job_id, issue_id):
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        bc.mc.go(c, bc.BASE + f"/#review/1/a{job_id}")
        click("#job-review-detail .ri-panel summary")
        wait(f"""visible(q('[data-ri-id="{issue_id}"] [data-ri-work]'))
              && q('[data-issue-screen] video')?.readyState>=2""", "原版审核与画面问题")

    def open_dialog(issue_id):
        click(f'[data-ri-id="{issue_id}"] [data-ri-work]')
        item = f'.iw-dialog [data-iw-item="{issue_id}"]'
        wait(f"visible(q('{item}'))", "指定画面问题")
        assert c.eval(f"q('{item}').open"), "从原问题进入应展开目标卡片"
        return item

    def dispatch(item):
        click(f"{item} [data-iw-dispatch]")
        wait(f"""q('{item}')?.dataset.state==='dispatched'""", "派发已回读")

    # 预留两镜和一条作业，让本集的镜号、镜头主键与作业主键各不相同。
    uid = bc.mc._admin_id()
    pid = create("/api/projects", name="画面问题验收")
    previous = create(f"/api/projects/{pid}/episodes", title="序章")
    for i in range(2):
        create(f"/api/episodes/{previous}/shots", summary=f"序章镜头 {i+1}", duration=2)
    eid = create(f"/api/projects/{pid}/episodes", title="桥边等雨")
    shots = [create(f"/api/episodes/{eid}/shots", summary=text, prompt=text, duration=2,
                    transition="crossfade" if i == 1 else "cut")
             for i, text in enumerate(["撑伞", "收伞", "进门"])]

    def approved(index, color, seconds=2):
        return _make_approved_video(pid, eid, shots[index], uid, color, seconds=seconds)["id"]

    approved(0, "black")
    old = [approved(i, color) for i, color in enumerate(["red", "blue", "green"])]
    api("/api/context", "PUT", {"project_id": pid, "episode_id": eid})
    original = compose(old)
    single = issue(old[1], "单镜核对 <em>伞柄</em> 合拢声", 300, sound=True)
    multi = issue(original, NOTE, 500)
    returned = api(f"/api/jobs/{original}/review-sign", "POST", {
        "base_version": review(original)["base_version"], "anchor": "artifact",
        "decision": "returned", "note": "退回整片，检查伞面"})["signatures"]
    assert returned[0]["decision"] == "returned"
    signatures = [review(jid)["signatures"] for jid in old]
    assert all(sign[0]["decision"] == "approved" for sign in signatures)

    bc.viewport(c, 1440, 960)
    open_review(original, multi)
    click(f'[data-ri-id="{multi}"] [data-ri-locate]')
    wait("visible(q('.ri-pin')) && q('[data-issue-screen] video').currentTime===.5", "原问题定位")
    card = open_dialog(multi)
    selected = f"""qa('{card} [data-iw-shot]:checked').map(el=>Number(el.dataset.iwShot))"""
    assert c.eval(selected) == shots[:1], "按问题时间推荐镜头"
    click(f'{card} [data-iw-shot="{shots[0]}"]')
    assert c.eval(f"q('{card} [data-iw-dispatch]').disabled"), "空选禁止派发"
    click(f'{card} [data-iw-shot="{shots[0]}"]')
    click(f'{card} [data-iw-shot="{shots[1]}"]')
    assert c.eval(selected) == shots[:2]
    screen("issue-work-select")
    screen("issue-work-mobile", 390)
    press(c, "Escape")
    wait("!visible(q('.iw-dialog'))", "取消选择")
    assert not progress(multi)["dispatched"] and c.eval("patches.length") == 0
    bc.viewport(c, 1440, 960)
    open_dialog(multi)
    click(f'{card} [data-iw-shot="{shots[1]}"]')
    dispatch(card)
    record = progress(multi)
    assert [(t["shot_id"], t["job_id"]) for t in record["targets"]] == list(zip(shots[:2], old[:2], strict=True))
    assert not record["verification"] and not record["issue"]["resolved_at"]
    assert c.eval("patches[0].body.shot_ids") == shots[:2] and c.eval("patches.length") == 1
    assert not progress(single)["dispatched"]
    click(".iw-dialog [data-iw-close]")
    assert not c.eval(f"""!!q('[data-ri-id="{multi}"] [data-ri-state=resolve]')"""), "已派发不可直接解决"
    print("通过 · 已退回成片按时间定位，手机布局、取消、多镜派发与未派发单镜隔离", flush=True)

    open_review(original, multi)
    open_dialog(multi)
    screen("issue-work-pending")
    click(f'{card} [data-iw-open="{shots[0]}"]')
    wait(f"""location.hash==='#shot/0/a{shots[0]}' && q('#sw-review-target')?.dataset.reviewJob==='{old[0]}'""",
         "重载后回到派发时的来源工作台")
    click("#sw-back")
    wait(f"""location.hash==='#review/1/a{original}' && q('{card}')?.open===true""", "工作台返回原成片问题")
    click(f'{card} [data-iw-open="{shots[0]}"]')
    baseline_jobs = api(f"/api/jobs?episode_id={eid}")
    click(f'#sw-issue-work [data-iw-generate="{shots[0]}"]')
    wait("visible(q('#jm-rework-context')) && visible(q('#jm-append-issue'))", "返工草稿")
    context = c.eval("q('#jm-rework-context').textContent")
    assert f"画面问题 #{multi}" in context and "第 1 镜" in context and NOTE in context, context
    assert c.eval("q('#jm-project').disabled && q('#jm-capability').disabled")
    assert c.eval("q('#jm-prompt').value") == "clip-red", "仅沿用当前来源提示词"
    click("#jm-append-issue")
    assert NOTE in c.eval("q('#jm-prompt').value"), "主动追加问题意见"
    click("#jm-cancel")
    wait("!visible(q('#job-modal')) && visible(q('#gen-rework-drafts [data-resume-draft]'))", "保留草稿")
    click("#gen-rework-drafts [data-resume-draft]")
    wait("visible(q('#jm-rework-context'))", "继续同一问题草稿")
    assert NOTE in c.eval("q('#jm-prompt').value")
    click("#jm-cancel")
    assert [j["id"] for j in api(f"/api/jobs?episode_id={eid}")] == [j["id"] for j in baseline_jobs]
    print("通过 · 派发到已签镜头的返工草稿，意见手动追加、草稿续写与零自动提交", flush=True)

    open_review(old[1], single)
    click(f'[data-ri-id="{single}"] [data-ri-locate]')
    wait("q('.ri-pin').hidden && Math.abs(q('[data-issue-screen] video').currentTime-.3)<.01", "按声音时间定位")
    single_card = open_dialog(single)
    assert c.eval(f"q('{single_card}').textContent.includes('音画同步')"), "返工保留音画类型"
    assert c.eval(f"""q('{single_card}').textContent.includes('<em>伞柄</em>') &&
         !q('{single_card} em')"""), "审核意见按纯文本显示"
    dispatch(single_card)
    assert [t["job_id"] for t in progress(single)["targets"]] == [old[1]]
    click(".iw-dialog [data-iw-close]")
    # 新第一镜延长一秒。不同环境的编码会有尾帧取整，按两版实际时间线核对取帧。
    first = approved(0, "yellow", 3)
    partial = compose([first, *old[1:]])
    open_review(original, multi)
    open_dialog(multi)
    assert c.eval(f"""q('{card}').dataset.state==='dispatched'
       && !visible(q('{card} [data-iw-compare]')) && !visible(q('{card} [data-iw-compose]'))"""), "漏换一镜不可合成或复核"
    record = progress(multi)
    assert record["verification"] is None and not record["issue"]["resolved_at"]
    assert [t["candidate"] and t["candidate"]["job_id"] for t in record["targets"]] == [first, None]
    click(".iw-dialog [data-iw-close]")
    second = approved(1, "yellow")
    assert progress(multi)["verification"] is None
    open_dialog(multi)
    assert c.eval(f"visible(q('{card} [data-iw-compose]')) && !q('{card} [data-iw-compare]')"), "待合成不可复核"
    # 把第一镜锁回已签原片，另一个工作版仍正确。必须按镜区分冲突，不能笼统报已签。
    def pin_original(active):
        current = api(f"/api/shots/{shots[0]}/workbench?job_id={old[0]}")
        clip = next(x for x in current["videos"]["jobs"] if x["job_id"] == old[0])
        selection = {"job_id": old[0], "artifact_index": clip["media_index"],
                     "artifact_version": clip["artifact_version"], "review_id": clip["review_id"]}
        api(f"/api/shots/{shots[0]}/cut", "PUT",
            {"expected_revision": current["setting"]["revision"], "selection": selection if active else None})

    pin_original(True)
    click(f"{card} [data-iw-compose]")
    wait("qa('[data-cp-replacements] tbody tr').length===2", "原片与工作版、替换片关联")
    cells = c.eval("qa('[data-cp-replacements] tbody tr').map(tr=>[...tr.cells].map(td=>td.innerText))")
    print("换片读取", cells, flush=True)
    assert cells[0][1:4] == [f"#{jid} · 第 1 件" for jid in (old[0],old[0],first)], cells
    assert cells[1][1:4] == [f"#{jid} · 第 1 件" for jid in (old[1],second,second)], cells
    assert "其他作业" in cells[0][-1] and "文件一致" in cells[1][-1], "识别已签候选与工作版冲突"
    bc.capture(c,out,"换片冲突")
    pin_original(False)
    click("[data-check-files]")
    wait("qa('[data-cp-replacements] tbody td:last-child').filter(el=>el.innerText.includes('文件一致')).length===2",
         "重新读取两镜工作版")
    c.eval("window.changeRevision=true")
    click("[data-check-files]")
    wait("!q('[data-check-files]').disabled", "重新核对清单修订")
    assert c.eval("""!q('[data-cp-replacements] [data-fix-shot]') &&
          q('[data-cp-replacements] [role=status]').textContent.includes('已变化') &&
          !q('[data-cp-replacements]').innerText.includes('文件一致')"""), "修订已变不可沿用旧候选"
    c.eval("window.changeRevision=false")
    click("[data-cp-cancel]")
    wait(f"visible(q('{card} [data-iw-compose]'))", "取消返回原问题")
    assert progress(multi)["verification"] is None
    click(".iw-dialog [data-iw-close]")
    open_review(original, multi)
    complete = compose([first, second, old[2]])
    assert len({original, partial, complete}) == 3
    ready = progress(multi)
    assert ready["verification"]["job_id"] == complete and not ready["issue"]["resolved_at"]
    assert progress(single)["verification"]["job_id"] == second
    print("通过 · 只替换一镜的成片不可复核，两镜替换且重新合成后等待人工决定", flush=True)

    click("#review-issue-work")
    wait(f"q('{card}')?.dataset.state==='verify'", "清单待复核")
    if not c.eval(f"q('{card}').open"):
        click(f"{card} summary")
    click(f"{card} [data-iw-compare]")
    wait("""qa('.iw-compare video').length===2 &&
         qa('.iw-compare video').every(v=>v.readyState>=2 && !v.seeking) &&
         visible(q('.iw-dialog [data-iw-verify]'))""", "两版画面就绪")
    assert c.eval("qa('.iw-compare video').map(v=>new URL(v.src).pathname)") == [
        f"/api/jobs/{jid}/artifacts/0" for jid in (original, complete)], "复核只对照原版和完整替换版"
    times = "qa('.iw-compare video').map(v=>Math.round(v.currentTime*1000)).join()"
    old_rows, new_rows = timelines[original], timelines[complete]
    mapped = int(.5 + 500 * new_rows[0]["duration_ms"] / old_rows[0]["duration_ms"])
    second_mid = ",".join(str(rows[1]["start_ms"] + (rows[1]["duration_ms"] + 1)//2) for rows in (old_rows, new_rows))
    assert mapped > 700 and c.eval(times) == f"500,{mapped}", "新版按镜内相对位置定位"
    assert c.eval("qa('.iw-marker').length===1 && visible(q('.iw-compare article:first-child .iw-marker'))")
    assert c.eval("pixels()[0][0]>225 && pixels()[0][1]<25 && pixels()[1][0]>225 && pixels()[1][1]>225"), "新版确实换色"
    click(f'[data-iw-pair="{shots[1]}"]')
    wait(f"""{times}==='{second_mid}' && !visible(q('.iw-marker')) &&
        visible(q('[data-iw-verify]'))""", "双侧第二镜中帧")
    assert c.eval("pixels()[0][2]>225 && pixels()[1][0]>225 && pixels()[1][1]>225"), "第二镜单独复核"
    click("[data-iw-restore]")
    wait(f"""{times}==='500,{mapped}' && visible(q('.iw-marker')) && visible(q('[data-iw-verify]'))""", "回到原标记")
    c.cmd("Runtime.evaluate", expression="q('[data-iw-link]').click()", userGesture=True)
    wait("qa('.iw-compare video').every(v=>!v.paused && v.currentTime>.55)", "按复核偏移联播")
    assert c.eval("qa('.iw-compare video').map(v=>v.muted)") == [False, True]
    click("[data-iw-sound]")
    assert c.eval("qa('.iw-compare video').map(v=>v.muted)") == [True, False]
    click("[data-iw-link]")
    wait("qa('.iw-compare video').every(v=>v.paused && v.controls)", "解除复核联播")
    click("[data-iw-restore]")
    wait(f"{times}==='500,{mapped}' && visible(q('.iw-marker')) && visible(q('[data-iw-verify]'))", "联播后定位")
    screen("issue-work-compare")
    screen("issue-work-compare-mobile", 390)
    assert not progress(multi)["issue"]["resolved_at"]
    click(".iw-dialog [data-iw-verify]")
    wait(f"q('{card}')?.dataset.state==='resolved'", "复核后原问题已解决")
    solved = progress(multi)["issue"]
    assert solved["resolved_at"] and solved["verified_job_id"] == complete
    assert not progress(single)["issue"]["resolved_at"]
    verify, = c.eval("patches.filter(x=>x.body.action==='verify')")
    assert verify["path"] == f"/api/jobs/{original}/review-issues/{multi}"
    assert verify["body"]["revision"] == ready["issue"]["revision"]
    assert verify["body"]["verification_job_id"] == complete
    assert verify["body"]["verification_base_version"] == review(complete)["base_version"]
    assert review(original)["signatures"] == returned
    assert [review(jid)["signatures"] for jid in old] == signatures
    assert not any(review(jid)["signatures"] for jid in (partial, complete))
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 新旧画面、版本、解决记录、单镜待办与整片签字相互独立", flush=True)

    # 同事在复核期间更改指派。旧修订提交失败后只刷新，重新确认才写入。
    click('[data-iw-filter="verify"]')
    assert not c.eval(f"!!q('{card}')")
    click(f"{single_card} [data-iw-compare]")
    wait("visible(q('[data-iw-verify]'))", "单镜可复核")
    wait("qa('.iw-compare video').length===2 && qa('.iw-compare video').every(v=>v.readyState>=2 && !v.seeking)", "单镜音画就绪")
    assert c.eval(times) == "300,300" and c.eval("q('.iw-compare .iw-marker').hidden"), "声音复核仅按时间定位"
    current = progress(single)["issue"]
    api(f"/api/jobs/{old[1]}/review-issues/{single}", "PATCH", {
        "action": "assign", "assignee_id": uid, "revision": current["revision"]})
    click("[data-iw-verify]")
    wait(f"""q('{single_card}')?.dataset.state==='verify' &&
        q('.iw-status')?.textContent.includes('变化')""", "旧修订核对失败后刷新原问题")
    assert not progress(single)["issue"]["resolved_at"]
    click('[data-iw-filter="mine"]')
    click(f"{single_card} [data-iw-compare]")
    click("[data-iw-verify]")
    wait(f"q('{single_card}')?.dataset.state==='resolved'", "按新修订复核")
    assert progress(single)["issue"]["verified_job_id"] == second
    click(f"{single_card} [data-iw-reopen]")
    wait(f"q('{single_card}')?.dataset.state==='verify'", "重新打开保留派发范围")
    click(f"{single_card} [data-iw-cancel]")
    assert progress(single)["dispatched"]
    click(f"{single_card} [data-iw-confirm]")
    wait(f"q('{single_card}')?.dataset.state==='pending'", "二次确认才撤销派发")
    reopened = progress(single)
    assert not reopened["dispatched"] and not reopened["issue"]["resolved_at"]
    assert progress(multi)["issue"]["verified_job_id"] == complete
    assert review(old[1])["signatures"] == signatures[1]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 单镜音画按时间复核、复核中改派拦截旧修订、待复核与我的指派筛选、单镜重开和撤销", flush=True)


def main(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutation:
        module, original, change, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + module, original, change) as copy:
            try:
                main(frontend=copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
    else:
        main(screenshots=args.screenshots)
