"""空库、真 Worker、FFmpeg 和 Chrome。验证预演交付、阶段目标和两个作业抽屉。"""
from __future__ import annotations

import json
import os

import production_browser_check as bc

mc = bc.mc


def wait(c, expr):
    assert bc.wait_for(c, expr, timeout=6), (expr, c.eval("[location.hash,window.__errs,document.body.innerText.slice(-500)]"))


def seed(token):
    import worker
    from db import get_conn
    from repositories.content import shots
    from tests.test_m3_features import _make_approved_video, _write_test_png

    def post(path, **data):
        return bc.api(path, token, "POST", data)

    pid = post("/api/projects", name="交付验收")["id"]
    eid = post(f"/api/projects/{pid}/episodes", title="启程")["id"]
    aid = post(f"/api/projects/{pid}/assets", kind="character", name="阿昭")["id"]
    sids = [post(f"/api/episodes/{eid}/shots", summary=name, duration=1.2,
                 asset_ids=[aid], prompt=name)["id"] for name in ("开场", "回眸")]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    path = f"shots/{pid}/preview.png"
    _write_test_png(mc.TMP / "files" / path, color="goldenrod")
    for sid in sids:
        shots.set_frame_image(sid, first_frame_image=path)

    def compose(mode):
        comp = post(f"/api/projects/{pid}/compositions", episode_id=eid,
                    width=640, height=360, fps=24, mode=mode)
        assert worker.run_once("preview-check") == comp["job_id"]
        assert bc.api(f"/api/compositions/{comp['id']}", token)["status"] == "succeeded"
        post(f"/api/jobs/{comp['job_id']}/review-sign", decision="approved", anchor="artifact")
        return comp["id"]

    still = compose("animatic")
    video = _make_approved_video(pid, eid, sids[0], mc._admin_id(), "red")
    mixed = compose("animatic")
    board = bc.api(f"/api/projects/{pid}/production?episode_id={eid}", token)
    assert not board["overview"]["delivered_episodes"]
    assert board["overview"]["current"]["preview_confirmed"]
    # 插入已清理的第 0 件，确保真实文件仍以清单下标 1 访问。
    paths = json.loads(video["result_paths_json"])
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                     (json.dumps(["missing.mp4", *paths]), video["id"]))
    empty = post("/api/jobs", project_id=pid, episode_id=eid, shot_id=sids[1], capability="video",
                 execution_mode="local", provider_code="mock", model_code="mock-1", prompt="空作业")
    return still, mixed, video["id"], empty["id"], sids[0], pid, eid


def check_timeline(c, still, mixed, first):
    mc.go(c, mc.BASE + "/#composition/0")
    for cid, expected in [(still, ["预演静帧", "预演静帧"]), (mixed, ["已审", "预演静帧"])]:
        button = f'[data-open-comp="{cid}"]'
        wait(c, f"!!q('{button}')")
        c.eval(f"q('{button}').click()")
        wait(c, f"!!q('tr.sel {button}') && qa('.cp-shot').length === 2")
        labels = c.eval("qa('.cp-shot .chip').map(el=>el.textContent)")
        assert labels == expected, labels
        assert c.eval("qa('.cp-track-seg.animatic').length") == expected.count("预演静帧")
        assert c.eval("qa('.cp-shot .chip.green').length") == expected.count("已审")
        print("通过 · 真实预演时间线与镜号标签", labels, flush=True)
    tones = c.eval("""(async()=>{
      const {timelineMedia} = await import('/js/timeline-media.js');
      return [null, {}, {review:'unknown',verdict:'approved'}, {media_kind:'image',review:'approved'},
         {media_kind:'video',review:'approved'}, {verdict:'animatic'}, {review:'returned'}]
        .map(video => timelineMedia(video).tone);
    })()""")
    assert tones == ["gray", "gray", "gray", "amber", "green", "amber", "red"], tones
    print("通过 · 未知状态保持中性，旧字段可读，静帧优先", flush=True)
    mc.go(c, mc.BASE + "/#production/0")
    wait(c, "!!q('#pb-shot-tasks')")
    assert c.eval("document.body.innerText.includes('预演已确认')")
    assert c.eval("document.body.innerText.includes('1 个待补资产，2 镜受影响')")
    # seed 在签字后改过清单，签字已失效，不能降为可选建议。
    assert not c.eval("!!q('[data-plan-filter=optional]')")
    assert c.eval("Number(q('[data-task-group=assets] [data-task-shot]').dataset.taskShot)") == first
    c.eval("q('[data-plan-stage=assets]').click()")
    wait(c, f"location.hash.includes('shot/0/a{first}')")
    print("通过 · 已签预演单列，资产阶段与逐镜列表定位一致", flush=True)


def check_drawers(c, jid, empty):
    mc.go(c, mc.BASE + "/#generate/0")
    wait(c, f"""!!q('[data-open="{jid}"]') && !!q('[data-open="{empty}"]')""")
    c.eval(f"""(async()=>{{
      const {{bindAssetJobDrawer}}=await import('/js/views/asset-job-drawer.js');
      const {{api}}=await import('/js/api.js');
      const root=document.createElement('aside');
      root.innerHTML='<div data-ad-gens-fold><button data-ad-job-open="{jid}">作业</button>'
        +'<button data-ad-job-open="{empty}">空作业</button></div><section id="ad-job-drawer">'
        +'<div id="ad-job-drawer-body"></div></section>';
      document.body.append(root);bindAssetJobDrawer(root,()=>{{}});
      window.jobsApi=api;window.readActual=api.jobArtifacts;
    }})()""")
    for prefix, attr in [("ad-job", "data-ad-job-open"), ("gen", "data-open")]:
        host = f"#{prefix}-drawer-body"
        show = f"""q('[{attr}="{jid}"]').click()"""
        blank = f"""q('[{attr}="{empty}"]').click()"""
        c.eval(show)
        wait(c, f"!!q('{host} .drawer-h')")
        assert c.eval(f"q('{host}').innerText.includes('产物（2）')"), c.eval(f"q('{host}').innerText")
        wait(c, f"!!q('{host} video.artifact-video')")
        assert c.eval(f"qa('{host} a.artifact').map(a=>a.pathname)") == [f"/api/jobs/{jid}/artifacts/1"]
        assert c.eval(f"q('{host} video.artifact-video').src.endsWith('/artifacts/1')")
        assert c.eval(f"q('{host}').innerText.includes('文件已清理')")
        c.eval(blank)
        wait(c, f"q('{host}').innerText.includes('还没有产物')")
        c.eval("jobsApi.jobArtifacts=async()=>{throw Error('模拟断网')};" + show)
        wait(c, f"!!q('{host} [data-artifacts-retry]')")
        assert c.eval(f"!q('{host}').innerText.includes('产物（0）')")
        c.eval(f"jobsApi.jobArtifacts=readActual;q('{host} [data-artifacts-retry]').click()")
        wait(c, f"!!q('{host} video.artifact-video') && q('{host}').innerText.includes('产物（2）')")
        c.eval("window.release=null;jobsApi.jobArtifacts=()=>new Promise(r=>window.release=r);" + show)
        wait(c, "!!window.release")
        c.eval("jobsApi.jobArtifacts=readActual;" + blank)
        wait(c, f"q('{host}').innerText.includes('还没有产物')")
        c.eval(f"(async()=>{{release(await readActual({jid}));await new Promise(r=>setTimeout(r,100))}})()")
        assert c.eval(f"q('{host}').innerText.includes('还没有产物') && !q('{host} video')")
        print(f"通过 · {prefix} 抽屉清单数量、原始下标、清理提示、空列表、失败重读、迟到响应", flush=True)
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def check_project_target(c, token, pid, eid):
    mc.go(c, mc.BASE + "/#projects")
    wait(c, f"""!!q('[data-more="{pid}"]')""")
    c.eval("""q('#btn-new-project').click(); q('#np-delivery').value='animatic';
      q('#np-cancel').click(); q('#btn-new-project').click()""")
    assert c.eval("q('#np-delivery').value") == "standard"
    c.eval("q('#np-cancel').click()")
    c.eval(f"""q('[data-more="{pid}"]').click();q('#row-menu [data-act="edit"]').click()""")
    # 增强下拉框隐藏原生 select，按实际显示的控件验收，并点选交付目标。
    wait(c, "!!(q('#ed-delivery').closest('.fv-pick')?.querySelector('.fv-pick-btn') || q('#ed-delivery')).offsetWidth")
    assert c.eval("q('#ed-delivery').value") == "standard"
    c.eval("""{
        const select=q('#ed-delivery'), button=select.closest('.fv-pick')?.querySelector('.fv-pick-btn');
        if (button) {
          button.click();
          const list=document.getElementById(button.getAttribute('aria-controls'));
          const index=[...select.options].findIndex(o=>o.value==='animatic');
          list.querySelector('[data-i="'+index+'"]').click();
        } else {
          select.value='animatic';
          select.dispatchEvent(new Event('change',{bubbles:true}));
        }
    }""")
    assert c.eval("q('#ed-delivery').value") == "animatic"
    c.eval("q('#ed-save').click()")
    wait(c, "!q('#edit-modal')?.offsetWidth")
    current = bc.api(f"/api/projects/{pid}/production?episode_id={eid}", token)["overview"]["current"]
    assert current["delivery_mode"] == "animatic" and current["delivered"], current
    mc.go(c, mc.BASE + "/#production/0")
    wait(c, "q('[data-records=episodes]')?.innerText.includes('故事板 v2 已签字')")
    print("通过 · 正式目标默认，修改为动态故事板后按当版预演签字", flush=True)


def check_signed_cut(c, token):
    import services
    import worker
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    pid = post("/api/projects", name="签字和出包")["id"]
    eid = post(f"/api/projects/{pid}/episodes", title="风起")["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    services.create_document(pid, eid, "novel", "风起", "一阵风吹过。", "admin")
    sid = post(f"/api/episodes/{eid}/shots", summary="风起", prompt="风起", duration=2)["id"]
    _make_approved_video(pid, eid, sid, mc._admin_id(), "black", seconds=2)
    comp = post(f"/api/projects/{pid}/compositions", episode_id=eid, width=640, height=360, fps=24)
    assert worker.run_once("quality") == comp["job_id"]
    post(f"/api/jobs/{comp['job_id']}/review-sign", decision="approved", anchor="artifact")
    cid = comp["id"]
    url = f"/api/compositions/{cid}"

    def desk(quality, batch):
        mc.go(c, mc.BASE + "/#production")
        wait(c, "!!q('[data-plan-delivery]')")
        assert c.eval(f"""['原稿准备','小说 1','从小说提取','正式片 v1 已签字','目标版已签','{quality}','{batch}']
          .every(text=>document.body.innerText.includes(text)) && !document.body.innerText.includes('已交付')""")
        assert c.eval(f"q('[data-episode-delivery]').dataset.targetId==='{cid}'")

    desk("尚未质检", "暂无批次")
    assert c.eval("!!q('[data-lead=quality]')")
    c.eval("q('[data-plan-start]').click()")
    wait(c, f"!!q('[data-composition-id=\"{cid}\"]') && !!q('.dq-dialog [data-dq-run]')")
    report = post(url + "/quality")["report"]
    assert not report["errors"] and report["warnings"]
    desk("质检待复核", "暂无批次")
    post(url + "/quality/confirm", token=report["token"], reason="测试画面保持黑场")
    desk("质检通过", "暂无批次")
    assert not c.eval("!!q('[data-task-group=quality]')")
    c.eval("q('[data-plan-delivery]').click()")
    wait(c, f"q('[data-ship]')?.dataset.ship==='{cid}' && q('[data-ship-build]')?.disabled===false")
    post(url + "/deliveries", proof=bc.api(url + "/delivery", token)["proof"])
    desk("质检通过", "出包记录 D01")
    c.eval("q('[data-episode-delivery]').click()")
    wait(c, f"q('[data-ship]')?.dataset.ship==='{cid}' && q('.ship-num')?.textContent==='D01'")
    # 同一隔离会话内切换试点视图，检查工作台同版直达与窄屏。
    c.eval("""(async()=>{
      const {store}=await import('/js/store.js');
      store.pilots={...store.pilots,desktop_preparation:true};
      q('[data-progress]').click();
    })()""")
    wait(c, "q('#panel-deliver')?.innerText.includes('出包记录 D01')")
    for width in (390, 1280):
        bc.viewport(c, width, 810)
        wait(c, "document.documentElement.scrollWidth<=innerWidth")
    c.eval("q('[data-stage-action=deliver]').click()")
    wait(c, f"q('[data-ship]')?.dataset.ship==='{cid}' && q('.ship-num')?.textContent==='D01'")
    print("通过 · 原稿准备、目标版签字、质检提示与复核、同版批次 D01、两种工作台直达", flush=True)


def main():
    os.environ.update(FASTVIDEO_FFMPEG="ffmpeg", FASTVIDEO_FFPROBE="ffprobe")
    with bc.isolated_browser("window.q=s=>document.querySelector(s);window.qa=s=>[...document.querySelectorAll(s)]") as (c, token):
        check_signed_cut(c, token)
        still, mixed, job, empty, first, pid, eid = seed(token)
        check_drawers(c, job, empty)
        check_timeline(c, still, mixed, first)
        check_project_target(c, token, pid, eid)
        assert not c.eval("window.__errs"), c.eval("window.__errs")


if __name__ == "__main__":
    main()
