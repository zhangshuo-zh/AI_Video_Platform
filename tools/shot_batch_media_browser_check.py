"""空库、真实目录和 FFmpeg。先确认本地匹配，再校验上传目标、丢响应复用和审核跳转。"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc

RECORDER = bc.FORM_RECORDER + r"""
window.uploads = [];
window.signs = [];
window.faults = ['disconnect', 'partial', 'empty'];
const originalFetch = window.fetch;
window.fetch = async (input, init) => {
  const endpoint = new URL(input.url || input, location.href).pathname;
  if (endpoint.endsWith('/review-checklist') && init?.method === 'POST') {
    window.checkWrites = (window.checkWrites || 0) + 1;
    if (window.dropChecklist) {
      window.dropChecklist = false;
      const saved = await originalFetch(input, init);
      if (!saved.ok) throw new Error('未能写入测试清单');
      await saved.text();
      throw new TypeError('模拟清单已入库但回执丢失');
    }
  }
  if (endpoint.endsWith('/review-sign')) {
    signs.push({path:endpoint, body:JSON.parse(init.body)});
    if (window.signFault==='conflict') return Response.json({detail:'原件已变更'}, {status:409});
    if (window.signFault==='otherMedia') {
      const report = await (await originalFetch(endpoint.replace('-sign',''))).json();
      const body = JSON.parse(init.body);
      return Response.json({...report,whole_approved:false,media_index:1,counts:{returned:1},
        signatures:[{anchor:body.anchor, decision:body.decision, note:body.note}]});
    }
    if (window.signFault==='wrong') {
      const report = await (await originalFetch(endpoint.replace('-sign',''))).json();
      return Response.json({...report,base_version:'wrong',whole_approved:true,block_reason:'',
        signatures:[{anchor:'artifact', decision:'approved', note:JSON.parse(init.body).note}]});
    }
    const result = await originalFetch(input, init);
    if (window.signFault==='hold') await new Promise(resolve=>window.resumeSign=resolve);
    if (window.signFault==='drop') {
      await result.text();
      throw new TypeError('模拟签字已入库但回执丢失');
    }
    return result;
  }
  if (!/\/shots\/\d+\/media$/.test(new URL(input.url || input, location.href).pathname)) {
    return originalFetch(input, init);
  }
  const data = Object.fromEntries(init.body);
  window.spareFile ||= data.file;
  data.file = data.file.name;
  uploads.push(data);
  const response = await originalFetch(input, init);
  if (response.ok && data.expected_seq === '2' && faults.length) {
    const fault = faults.shift();
    await response.text();
    if (fault === 'empty') return new Response('', {status: 201});
    if (fault === 'partial') return new Response('{"job_id":', {status: 201});
    throw new TypeError("模拟服务端已保存但客户端丢失响应");
  }
  return response;
};
window.row = name => qa('[data-bm-row]').find(r => r.querySelector('.bm-file strong').textContent === name);
window.picked = () => qa('[data-bm-pick]:checked').map(r => +r.closest('article').dataset.seq);
"""

MUTATIONS = {
    "pick-redraw": ("views/writing-batch-media.js", "if (picksOnly &&", "if (false &&",
                    "仅勾选不重建缩略图"),
    "pick-sync": ("views/writing-batch-media.js", "box.checked = ids.has(Number(box.dataset.bmPick));",
                  "void ids;", "清空勾选同步可见项"),
    "auto": ("shot-media-plan.js", "entry.choice ?? !warnings.length", "entry.choice ?? true", "重号和偏差须确认"),
    "exclusive": ("shot-media-plan.js", "other.choice = false", "other.choice = true", "重号只能勾选一条"),
    "retry": ("views/writing-batch-media.js", "e.file, e.key,", "e.file, String(Date.now()),", "重试沿用原键"),
    "stale": ("views/writing-batch-media.js", "401, 403, 404, 409", "401, 403, 404", "调序后停止后续上传"),
    "checklist": ("views/shot-workbench.js", "if (advance) advance.disabled = !next.can_approve;",
                  "if (advance) advance.disabled = false;", "人工清单未完成不能连审"),
    "receipt": ("views/shot-workbench.js", "receipt.base_version !== reviewTarget.artifact_version ||",
                "", "签字版本不符不推进"),
    "job": ("views/shot-workbench.js", "jobId: next.jobId, pendingFocus:", "jobId: null, pendingFocus:",
            "本批下一件不被另一版本顶替"),
    "permission": ("views/shot-workbench.js", "!store.can('review:sign') || d.videos.source_stale",
                   "d.videos.source_stale", "无签字权限不提交"),
    "back": ("views/shot-workbench.js", "batch?.active && batchPosition", "false && batchPosition",
             "返回原镜仍显示本批已签作业"),
    "return-media": ("views/shot-workbench.js", "receipt.media_index === videoArtifactIndex(reviewTarget)",
                     "true", "退回签字错件不推进"),
    "return-note": ("views/shot-workbench.js", "advance.disabled || !note.value.trim()",
                    "advance.disabled", "未填写退回意见不能连审"),
}


def fixture(folder):
    folder.mkdir()
    for filename, color in [("01.mp4", "teal"), ("Shot002_v1.mp4", "salmon"),
                            ("Shot002_v2.mp4", "coral"), ("第3镜.mp4", "steelblue"),
                            ("晚风 & 远景.mp4", "indigo"), ("E02_Shot001.mp4", "pink")]:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=2",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", str(folder / filename)], check=True)
    (folder / "04.mp4").write_bytes(b"broken")
    (folder / "任务.json").write_text("{}")


def check_plan(c):
    """用不连续镜号和 1 ms 的时长差检查边界，避免用数组位置代替真实镜号。"""
    result = c.eval("""(async () => {
      const {planMedia} = await import('/js/shot-media-plan.js');
      const shot = {seq:7, duration:4, job_summary:{total:0}, trim_in_ms:0, trim_out_ms:0};
      const check = (duration, opts={}) => {
        const entry = {seq:7, path:'07.mp4', preview:{duration}, choice:null};
        const p = planMedia([{...shot, seq:2}, {...shot, ...opts}], [entry]);
        return [p.selected.length, p.missing.map(s=>s.seq), p.rows[0].warnings];
      };
      return [check(3), check(5), check(5.001), check(2.999), check(4,{trim_in_ms:4000}),
              check(4,{trim_out_ms:4001}), check(4,{trim_out_ms:4000}), check(4,{job_summary:null})];
    })()""")
    assert all(missing == [2] for _, missing, _ in result)
    assert [n for n, _, _ in result] == [1, 1, 0, 0, 0, 0, 1, 0], result
    assert "粗剪" in result[4][2][0] and "未核实" in result[7][2][0], result
    print("通过 · 非连续镜号、25% 边界、粗剪出入点及作业历史缺失", flush=True)


def check_advance(c, token, shots, ids, wait, click, screenshots):
    def verify_checks(job_id):
        assert c.eval("q('#sw-approve-next')?.disabled && q('[data-jsign=approved]').disabled"), "初始清单不能连审"
        codes = c.eval("qa('#sw-checks [data-state=pass]').map(b=>b.dataset.check)")
        original = bc.api(f"/api/jobs/{job_id}/review-checklist", token)
        required = {h["code"] for h in original["human"] if h["required"]}
        assert set(codes) == {h["code"] for h in original["human"]} and len(required) >= 2
        for i, code in enumerate(codes):
            selector = f'[data-check="{code}"][data-state=pass]'
            click(selector)
            wait(f"q('{selector}').classList.contains('primary')", code)
            if required.difference(codes[:i+1]):
                assert c.eval("q('#sw-approve-next').disabled"), "人工清单未完成不能连审"
        wait("visible(q('#sw-approve-next'))", "完成逐项核对后允许连审")

    verify_checks(ids[1])
    assert c.eval("q('#sw-return-next').disabled"), "未填写退回意见不能连审"
    click("#sw-note-time")
    assert c.eval("q('#sw-review-note').value.includes('[v#') && !q('#sw-return-next').disabled"), "时间标记同步退回状态"
    c.eval("""q('#sw-review-note').value='第二镜观察记录';
        q('#sw-review-note').dispatchEvent(new Event('input',{bubbles:true}))""")
    for width, height in [(320, 640), (390, 844), (820, 1024), (1440, 960)]:
        bc.viewport(c, width, height)
        wait("""(()=>{const b=q('#sw-approve-next'); b.scrollIntoView({block:'center'});
          const r=b.getBoundingClientRect();
          return b.innerText.includes('第 3 镜') && b.scrollWidth<=b.clientWidth+1 &&
            document.documentElement.scrollWidth<=innerWidth+1 &&
            b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))})()""", f"{width}px 连审按钮可触达")
        assert c.eval("""(()=>{const b=q('#sw-return-next'), r=b.getBoundingClientRect();
          return visible(b) && b.innerText.includes('第 3 镜') && b.scrollWidth<=b.clientWidth+1 &&
            b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))})()""")
        bc.capture(c, screenshots, f"approve-next-{width}")
    c.eval("""(async()=>{
        window.signFault='conflict';
        const {store}=await import('/js/store.js');
        const saved=store.permissions;
        store.permissions=saved.filter(p=>p!=='review:sign');
        window.writesBefore = checkWrites;
        try {
          q('#sw-approve-next').click(); q('#sw-return-next').click();
          qa('[data-jsign]').forEach(b=>b.click());
          q('#sw-checks [data-state=issue]').click();
        } finally {store.permissions=saved}
    })()""")
    assert c.eval("signs.length===0 && checkWrites===writesBefore"), "无签字权限不提交"
    c.eval("""window.dropChecklist=true;window.keepPlayer=q('#sw-review-target video')""")
    click("#sw-checks [data-state=issue]")
    wait("!!q('#sw-check-retry')", "写入回执丢失只能重读")
    assert c.eval("""q('[data-jsign=approved]').disabled && q('#sw-approve-next').disabled &&
        q('#sw-return-next').disabled && !q('[data-jsign=returned]').disabled &&
        !q('[data-jsign=rejected]').disabled && !q('.sd-check-title')"""), "失联后撤销放行"
    click("#sw-check-retry")
    wait("!!q('#sw-checks [data-state=issue].primary')", "重读实际写入")
    updated = bc.api(f"/api/jobs/{ids[1]}/review-checklist", token)
    assert updated["issues"] and updated["can_approve"] == c.eval("!q('[data-jsign=approved]').disabled")
    assert c.eval("""checkWrites===writesBefore+1 && !signs.length &&
        keepPlayer===q('#sw-review-target video') && q('#sw-review-note').value==='第二镜观察记录'""")
    click("#sw-checks [data-state=pass]")
    wait("""!q('#sw-checks [data-state=issue].primary') && !q('#sw-checks[aria-busy]') &&
        !q('#sw-approve-next').disabled && !q('#sw-return-next').disabled""", "恢复清单后再连审")
    print("通过 · 清单回执丢失后暂停放行，重读不重复写入，保留播放与意见", flush=True)
    c.eval("window.oldHost=q('#sw-review-target')")
    click("#sw-approve-next")
    wait("signs.length===1 && !oldHost.isConnected && visible(q('#sw-approve-next'))", "冲突停留本镜")
    assert c.eval(f"+q('#sw-review-target').dataset.reviewJob==={ids[1]} && q('#sw-review-note').value==='第二镜观察记录'")
    c.eval("window.signFault='wrong';window.oldHost=q('#sw-review-target')")
    click("#sw-approve-next")
    wait("oldHost!==q('#sw-review-target') && !!q('#sw-review-target')", "重读签字结果")
    assert c.eval(f"+q('#sw-review-target').dataset.reviewJob==={ids[1]} && q('#sw-review-note').value==='第二镜观察记录'"), (
        "签字版本不符不推进"
    )
    print("通过 · 逐项门槛、四档视口、409 与签字回执版本异常均停留原镜", flush=True)
    c.eval("window.signFault='otherMedia';window.oldHost=q('#sw-review-target')")
    click("#sw-return-next")
    wait("!oldHost.isConnected && !!q('#sw-review-target')", "等待错件回执处理")
    assert c.eval(f"""+q('#sw-review-target').dataset.reviewJob==={ids[1]} &&
        q('#sw-review-note').value==='第二镜观察记录' && signs.at(-1).body.decision==='returned'"""), "退回签字错件不推进"
    alternate = c.eval(f"""(async()=>{{
      const {{api}} = await import('/js/api.js');
      return (await api.importShotMedia({shots[2]},1,spareFile,'alternate-video')).job_id;
    }})()""")
    assert alternate not in ids
    assert bc.api(f"/api/shots/{shots[2]}/workbench", token)["review"]["pending"][0]["job_id"] == alternate
    c.eval("window.signFault='hold';q('#sw-approve-next').click();q('#sw-approve-next').click()")
    wait("!!window.resumeSign", "暂缓签字回执")
    assert c.eval("signs.length===4 && q('#sw-review-target').inert"), "提交中拦截连点"
    c.eval("window.signFault='';resumeSign()")
    wait(f"!!q('[data-jump=\"{shots[2]}\"][aria-current]')", "进入本批第三镜")
    assert c.eval(f"+q('#sw-review-target').dataset.reviewJob==={ids[2]}"), "本批下一件不被另一版本顶替"
    assert c.eval("!q('#sw-review-note').value && q('#sw-approve-next').disabled")
    second = bc.api(f"/api/jobs/{ids[1]}/review", token)
    assert second["whole_approved"] and second["signatures"][0]["note"] == "第二镜观察记录"
    assert not bc.api(f"/api/jobs/{ids[2]}/review", token)["signatures"]
    click("[data-step=prev]")
    wait(f"!!q('[data-jump=\"{shots[1]}\"][aria-current]')", "手动返回第二镜")
    assert c.eval(f"""!q('#sw-approve-next') && q('.sd-version .chip')?.textContent==='通过'
        && +q('#sw-review-target').dataset.reviewJob==={ids[1]}"""), "返回原镜仍显示本批已签作业"
    print("通过 · 连点只签一次，下一件保留未签状态，手动返回已签镜", flush=True)
    click("[data-step=prev]")
    wait(f"+q('#sw-review-target')?.dataset.reviewJob==={ids[0]}", "首镜")
    verify_checks(ids[0])
    c.eval("window.signFault='drop'")
    click("#sw-approve-next")
    wait("q('.sd-version .chip')?.textContent==='通过' && !q('#sw-approve-next')", "签字丢回执后只读本镜")
    assert c.eval(f"signs.length===5 && +q('#sw-review-target').dataset.reviewJob==={ids[0]}")
    click(f'[data-jump="{shots[3]}"]')
    wait(f"+q('#sw-review-target')?.dataset.reviewJob==={ids[3]}", "末镜")
    assert c.eval("!q('#sw-approve-next') && q('[data-jsign=approved]').disabled")
    click("[data-step=prev]")
    wait(f"+q('#sw-review-target')?.dataset.reviewJob==={ids[2]}", "手动定位本批第三镜")
    verify_checks(ids[2])
    c.eval("window.signFault='hold';window.resumeSign=null")
    click("#sw-approve-next")
    wait("!!window.resumeSign", "第三镜签字等待")
    c.eval("""(async()=>{const {renderView}=await import('/js/router.js');
        await renderView('writing',{sub:2});resumeSign()})()""")
    wait("visible(q('#shot-batch-media'))", "签字等待期间已离开镜头")
    assert c.eval("signs.length===6 && !q('#sw-review-target')")
    assert bc.api(f"/api/jobs/{ids[2]}/review", token)["whole_approved"]
    assert not bc.api(f"/api/jobs/{alternate}/review", token)["signatures"]
    assert not bc.api(f"/api/jobs/{ids[3]}/review", token)["signatures"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 权限撤销不写入，签字丢回执不重投，末镜不越界，已离开不抢回页面", flush=True)
    return alternate


def check(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token), TemporaryDirectory() as tmp:
        from repositories.jobs import jobs
        folder = Path(tmp) / "初剪"
        fixture(folder)
        pid = bc.api("/api/projects", token, "POST", {"name": "落日车站"})["id"]
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "归途"})["id"]
        shots = [bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                        {"summary": name, "duration": seconds, "prompt": name})["id"]
                 for name, seconds in [("站台上亮起路灯", 2), ("脚步停在黄线外", 2),
                                       ("列车缓缓驶入车站", 5), ("拉远，看见海岸线", 2)]]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})

        def wait(expr, label):
            assert bc.wait_for(c, expr, timeout=12), (label, c.eval(
                "[q('#batch-media')?.innerText.slice(-520), window.__errs, window.uploads]"))

        def click(selector):
            wait(f"visible(q('{selector}'))", selector)
            c.eval(f"q('{selector}').click()")

        def pick(name):
            c.eval(f"row('{name}').querySelector('[data-bm-pick]').click()")

        def screen(name):
            assert c.eval("""[q('#batch-media .modal-box'), q('#bm-body'), ...qa('.bm-row')].every(b =>
              b.scrollWidth<=b.clientWidth+1 && b.getBoundingClientRect().right<=innerWidth+1) &&
              q('#bm-close').getBoundingClientRect().bottom<=innerHeight+1"""), name
            bc.capture(c, screenshots, name)

        bc.viewport(c, 1440, 960)
        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-batch-media")
        many = Path(tmp) / "多版本"
        many.mkdir()
        for n in range(12):
            (many / f"Shot2_v{n}.mp4").write_bytes((folder / "Shot002_v1.mp4").read_bytes())
        (many / "远景.mp4").write_bytes((folder / "01.mp4").read_bytes())
        bc.choose_files(c, "#bm-dir", [many])
        wait("qa('.bm-row').length===12", "多页预览")
        click('[data-bm-tab="issues"]')
        click('[data-seq="2"] [data-bm-pick]')
        click("#bm-toggle")
        assert c.eval("""q('#bm-toggle').hidden && document.activeElement===q('[data-bm-tab=issues]')
            && q('#bm-submit').disabled"""), "仅有待核对项时清空后保留键盘焦点"
        click('[data-bm-page="1"]')
        assert c.eval("document.activeElement.dataset.bmPage==='-1' && qa('.bm-row').length===1")
        click("[data-bm-map]")
        c.eval("""const target = q('[data-bm-target]'); target.value='1';
                  target.dispatchEvent(new Event('change',{bubbles:true}))""")
        assert c.eval("""document.activeElement.closest('article')===row('远景.mp4') &&
                      q('[data-bm-tab=all]').ariaPressed==='true' &&
                      row('远景.mp4').querySelector('input').checked"""), "改派后跟随原文件"
        assert c.eval("picked()") == [1], "重号和偏差须确认"
        click('[data-seq="2"] [data-bm-pick]')
        assert c.eval("picked()") == [1, 2], "重号只能勾选一条"
        click('[data-bm-page="1"]')
        click('[data-seq="2"] [data-bm-pick]')
        assert c.eval("picked()") == [2], "重号只能勾选一条"
        click('[data-bm-page="-1"]')
        assert c.eval("""q('#bm-submit').textContent==='确认导入 2 镜' &&
            !q('[data-seq="2"] :checked') && !uploads.length"""), "重号只能勾选一条"
        click("#bm-close")
        click("#shot-batch-media")
        assert c.eval("!qa('.bm-row').length && !uploads.length")
        print("通过 · 13 个文件跨页改派、焦点跟随与关闭清理", flush=True)
        bc.choose_files(c, "#bm-dir", [folder])
        wait("qa('[data-bm-row]').length===7", "读目录完成")
        assert c.eval("picked()") == [1], "重号和偏差须确认"
        assert c.eval("""qa('.bm-thumb img').length===5 && q('#bm-overview').innerText.includes('忽略 1') &&
            q('#bm-overview').innerText.includes('重号 1') && row('第3镜.mp4').innerText.includes('25%') &&
            ['04.mp4','E02_Shot001.mp4'].every(n => row(n).querySelector('input').disabled &&
            !row(n).querySelector('[data-bm-map]')) && row('E02_Shot001.mp4').innerText.includes('集号')""")
        screen("batch-media")
        check_plan(c)
        bc.viewport(c, 390, 760)
        screen("batch-mobile")
        click('[data-bm-tab="missing"]')
        assert c.eval("qa('.bm-missing').length===1 && q('.bm-missing').textContent.includes('海岸线')")
        click('[data-bm-tab="issues"]')
        assert c.eval("qa('.bm-row').length===6")
        click('[data-bm-tab="all"]')
        bc.viewport(c, 1440, 960)
        click("[data-bm-play]")
        wait("q('#batch-media video')?.readyState>=2", "本机预览")
        click("#bm-close")
        bc.viewport(c, 390, 760)
        c.eval("""window.savedImages=qa('.bm-thumb img');window.savedBoxes=qa('[data-bm-pick]');
            q('#bm-body').scrollTop=125;window.savedTop=q('#bm-body').scrollTop""")
        assert c.eval("savedTop>0"), "移动端勾选保位须实际发生滚动"
        click("#bm-toggle")
        assert not c.eval("picked()"), "清空勾选同步可见项"
        assert c.eval("q('#bm-submit').disabled && q('#bm-toggle').textContent.includes('勾选无异常项')")
        click("#bm-toggle")
        assert c.eval("picked()") == [1]
        pick("Shot002_v1.mp4")
        assert c.eval("picked()") == [1, 2], "重号只能勾选一条"
        pick("Shot002_v2.mp4")
        assert c.eval("picked()") == [1, 2], "重号只能勾选一条"
        assert c.eval("row('Shot002_v2.mp4').querySelector('input').checked"), "重号只能勾选一条"
        pick("第3镜.mp4")
        assert c.eval("""savedImages.length===5 && savedImages.every((img,i)=>img===qa('.bm-thumb img')[i])
            && savedBoxes.every((box,i)=>box===qa('[data-bm-pick]')[i])"""), "仅勾选不重建缩略图"
        assert c.eval("""document.activeElement===row('第3镜.mp4').querySelector('input') &&
            q('#bm-body').scrollTop===savedTop && q('#bm-submit').textContent==='确认导入 3 镜'"""), "勾选保留焦点与列表位置"
        bc.viewport(c, 1440, 960)
        c.eval("""row('晚风 & 远景.mp4').querySelector('[data-bm-map]').click();
          const sel = q('[data-bm-target]'); sel.value='4'; sel.dispatchEvent(new Event('change',{bubbles:true}))""")
        assert c.eval("picked()") == [1, 2, 3, 4]
        assert not jobs.ids_for_project(pid) and not c.eval("uploads")
        print("通过 · 目录、缩略图、本地回放、手机布局、错集、损坏、重号互斥、手动补缺和偏差", flush=True)

        c.eval("q('#bm-submit').click(); q('#bm-submit').click(); q('#bm-close').click()")
        wait("q('#bm-message').textContent.includes('已暂停')", "仅完成当前镜")
        assert c.eval("uploads.length===1 && qa('[data-bm-review]').length===1")
        click("#bm-submit")
        wait("visible(q('#bm-retry')) && qa('[data-bm-review]').length===3", "捕获丢失响应")
        assert len(jobs.ids_for_project(pid)) == 4
        screen("batch-retry")
        for fault in ("断线", "201 响应截断", "201 空响应"):
            wait("!q('#bm-body').inert", "等待重试")
            assert c.eval("""row('Shot002_v2.mp4').innerText.includes('结果未确认') &&
                !row('Shot002_v2.mp4').querySelector('[data-bm-map]') &&
                row('Shot002_v1.mp4').querySelector('input').disabled"""), fault + "后须锁定同镜"
            click("#bm-retry")
        wait("qa('[data-bm-review]').length===4 && q('#bm-message').textContent.includes('复用 1')", "复用已入库视频")
        uploads = c.eval("uploads")
        names = ["01.mp4", "Shot002_v2.mp4", "第3镜.mp4", "晚风 & 远景.mp4"]
        assert [u["file"] for u in uploads] == names + [names[1]] * 3, uploads
        assert [int(u["expected_seq"]) for u in uploads] == [1, 2, 3, 4, 2, 2, 2], uploads
        assert all(u["expected_episode_id"] == str(eid) and u["expected_episode_seq"] == "1"
                   and u["expected_revision"] == "1" for u in uploads)
        assert all(u["request_key"] == uploads[1]["request_key"] for u in uploads[4:]), "重试沿用原键"
        ids = c.eval("qa('[data-bm-review]').map(b=>+b.dataset.bmReview)")
        assert set(ids) == set(jobs.ids_for_project(pid))
        for jid, sid, name in zip(ids, shots, names, strict=True):
            job = jobs.get(jid)
            params = json.loads(job["params_json"])
            assert job["shot_id"] == sid and params["filename"] == name
            assert params["sha256"] == hashlib.sha256((folder / name).read_bytes()).hexdigest()
            assert not bc.api(f"/api/jobs/{jid}/review", token)["signatures"]
        click(f'[data-bm-review="{ids[1]}"]')
        wait(f"q('#sw-review-target')?.dataset.reviewJob==='{ids[1]}'", "直达复用版本")
        assert c.eval("q('#sw-review-version').selectedOptions[0].textContent.includes('Shot002_v2.mp4')")
        assert c.eval("""qa('.sd-track img').length===4 &&
          qa('.sd-track img').every(img=>img.src.startsWith('data:image/jpeg;base64,')) &&
          !q('.sd-track video')"""), "选镜带应只复用本批已导入中间帧"
        click("[data-panel=preview]")
        assert c.eval("!!q('#sw-panel-preview .sd-rail') && qa('.sd-rail').length===1")
        click("[data-panel=review]")
        assert c.eval("!!q('#sw-panel-review .sd-rail') && qa('.sd-rail').length===1")
        print("通过 · 暂停、重入保护、丢失响应、仅重试失败、四镜回读文件哈希与审核版本", flush=True)
        alternate = check_advance(c, token, shots, ids, wait, click, screenshots)

        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-batch-media")
        bc.choose_files(c, "#bm-files", [folder / n for n in names[:2]])
        wait("qa('.bm-row').length===2", "多选已有视频")
        assert c.eval("!picked().length && qa('.bm-row').every(r=>r.innerText.includes('已有视频作业'))")
        assert c.eval("!visible(q('#bm-toggle')) && q('#bm-submit').disabled")
        pick(names[0])
        assert c.eval("visible(q('#bm-toggle')) && q('#bm-submit').textContent==='确认导入 1 镜'")
        click("#bm-toggle")
        assert c.eval("!picked().length && !visible(q('#bm-toggle')) && q('#bm-submit').disabled")
        for name in names[:2]:
            pick(name)
        bc.api(f"/api/episodes/{eid}/shots/reorder", token, "PUT",
               {"shot_ids": shots[::-1], "expected_shot_ids": shots})
        count = c.eval("uploads.length")
        click("#bm-submit")
        wait("!q('#bm-body').inert", "等待调序后响应")
        assert c.eval(f"uploads.length==={count + 1} && q('#bm-submit').hidden"), "调序后停止后续上传"
        assert set(jobs.ids_for_project(pid)) == {*ids, alternate}
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("通过 · 已有作业默认不选、预览后调序拦截整条剩余队列", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not args.mutation:
        check(screenshots=args.screenshots)
    else:
        module, original, change, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend(f"js/{module}", original, change) as copy:
            try:
                check(frontend=copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
