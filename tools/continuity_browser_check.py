"""跨镜检查。隔离分镜、真实色片与两段不同形态，含成片叠化、版本定位、标注、失效保护。"""
import argparse
from pathlib import Path

import production_browser_check as bc
from nav_keyboard_browser_check import press

RECORDER = bc.FORM_RECORDER + r"""
window.change = (sel,v) => { const el=q(sel); el.value=v; el.dispatchEvent(new Event('change',{bubbles:true})); };
window.loaded = () => qa('.ct-screen img').length===2 && qa('.ct-screen img').every(i=>i.complete && i.naturalWidth);
window.times = () => qa('.ct-frames output').map(o=>Math.round(parseFloat(o.textContent)*1000));
window.pixels = () => qa('.ct-screen img').map(i=>{
  const ctx=document.createElement('canvas').getContext('2d');
  ctx.drawImage(i,0,0,1,1);return Array.from(ctx.getImageData(0,0,1,1).data).slice(0,3);
});
"""
MUTATIONS = {
    "trim": ("continuity-plan.js", "startMs: s.trim_in_ms", "startMs: 0", "分镜遵守入出点"),
    "gap": ("continuity-plan.js", "if (link.gap)", "if (false)", "追踪同一道具再次出镜"),
    "fade": ("continuity-plan.js", "Math.max(start + fade, blocks[i - 1]?.end ?? start)", "start + fade", "成片避开叠化"),
    "black": ("continuity-plan.js", "s.transition === 'fade_black'", "false", "成片避开淡黑"),
    "draft": ("review-issues.js", "busy || event.defaultPrevented || event.key !== 'Escape'",
              "busy || event.key !== 'Escape'", "关对照窗保留标注草稿"),
}


def seed(token):
    from tests.test_m3_features import _make_approved_video

    def create(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = create("/api/projects", name="连续性验收")
    uri = f"/api/projects/{pid}"
    eid = create(uri + "/episodes", title="雨后初晴")
    actor = create(uri + "/assets", kind="character", name="季遥")
    prop = create(uri + "/assets", kind="prop", name="红伞")
    variants = [create(f"/api/assets/{actor}/variants", variant_type="outfit", name=n) for n in ["白衣", "青衣"]]
    rows = [
        ("季遥撑伞上桥", [actor, prop], [variants[0]], "red", "blue", 100, 1400),
        ("转身看向岸边", [actor], [variants[1]], "black", "yellow", 700, 2000),
        ("红伞落在台阶上", [prop], [], "green", None, 0, 0),
    ]
    ids, jobs = [], []
    for i, (summary, refs, forms, color, end_color, start, end) in enumerate(rows):
        sid = create(f"/api/episodes/{eid}/shots", summary=summary, duration=2, prompt=summary,
                     asset_ids=refs, variant_ids=forms, trim_in_ms=start, trim_out_ms=end,
                     transition=["cut", "crossfade", "fade_black"][i])
        video = _make_approved_video(pid, eid, sid, bc.mc._admin_id(), color, seconds=2, second_color=end_color)
        ids.append(sid)
        jobs.append(video["id"])
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return pid, eid, ids, jobs, prop


def check(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        import worker

        pid, eid, shots, jobs, prop = seed(token)

        def wait(expr, label):
            assert bc.wait_for(c, expr, timeout=10), (label, c.eval(
                "[location.hash,window.__errs,q('.ct-dialog')?.innerText.slice(-340),q('.ri-message')?.innerText]"))

        def click(selector):
            wait(f"visible(q('{selector}'))", selector)
            c.eval(f"q('{selector}').click()")

        def frames():
            wait("loaded()", "两侧帧就绪")

        def capture(name):
            assert c.eval("""[q('.ct-dialog .modal-box'),q('.ct-dialog .modal-body'),...qa('.ct-frames article')]
                .every(b=>b.scrollWidth<=b.clientWidth+1 && b.getBoundingClientRect().right<=innerWidth+1)
                && q('[data-ct-close]').getBoundingClientRect().top>=0 &&
                q('[data-ct-seen]').getBoundingClientRect().bottom<=innerHeight"""), name
            bc.capture(c, screenshots, name)

        bc.viewport(c, 1440, 960)
        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("[data-continuity]")
        frames()
        assert c.eval("times()") == [1320, 780], "分镜遵守入出点"
        assert c.eval("pixels()[0][2]>240 && pixels()[1][0]>240 && pixels()[1][1]>240")
        assert c.eval("q('#ct-light').textContent.includes('明暗跳变')")
        assert c.eval("q('.ct-info').textContent.includes('白衣 → 青衣')")
        capture("continuity-forms")
        click('[data-ct-zoom="left"]')
        wait("!!q('.modal-body[data-zoom=left]')", "放大单侧")
        press(c, "Escape")
        wait("!q('.ct-dialog').hidden && !q('.modal-body[data-zoom]')", "退出放大保留对照")
        click("[data-ct-seen]")
        frames()
        assert c.eval("q('#ct-status').innerText.includes('1 / 2') && q('#ct-pair').selectedIndex===1")
        c.eval("change('#ct-group',q('#ct-group optgroup option').value)")
        frames()
        assert c.eval("!q('[data-ct-seen]').disabled"), "角色对照与相邻切点进度独立"
        c.eval(f"change('#ct-group','{prop}')")
        frames()
        assert c.eval("q('.ct-info').textContent.includes('红伞再次出镜')"), "追踪同一道具再次出镜"
        assert c.eval("qa('#ct-bridge option').length===3 && times()[0]===750")
        bc.viewport(c, 390, 740)
        capture("continuity-mobile")
        bc.viewport(c, 1440, 960)
        c.eval("change('#ct-bridge',q('#ct-bridge option:nth-child(2)').value)")
        frames()
        assert c.eval("q('#ct-group').value==='cuts' && q('[data-ct-seen]').disabled")
        click("[data-ct-back]")
        frames()
        assert c.eval(f"q('#ct-group').value==='{prop}' && times()[0]===750")
        click("[data-ct-close]")
        print("通过 · 分镜真实入出点、颜色、形态、间隔引用、移动端、核对与切点跳转", flush=True)

        comp = bc.api(f"/api/projects/{pid}/compositions", token, "POST", {"episode_id": eid, "fps": 24})
        cid, jid = comp["id"], comp["job_id"]
        assert worker.run_once("continuity") == jid
        data = bc.api(f"/api/compositions/{cid}", token)
        assert data["status"] == "succeeded", data.get("error_message")
        bc.mc.go(c, bc.BASE + f"/#composition/0/a{cid}")
        wait("!!q('.cp-video')", "成片播放源")
        c.eval(f"window.original=q('.cp-video').src;q('.cp-video').src='/api/jobs/{jobs[0]}/artifacts/0'")
        click("[data-continuity]")
        wait("q('.ct-dialog')?.innerText.includes('成片版本与当前预览不符')", "拒绝错版播放器")
        c.eval("q('.cp-video').src=window.original")
        click("[data-ct-reload]")
        frames()
        assert c.eval("times()") == [920, 1380], "成片避开叠化"
        assert c.eval("pixels()[0][2]>225 && pixels()[1][0]>225 && pixels()[1][1]>225")
        assert not c.eval("!!q('[data-ct-issue]')")
        click('[data-ct-step="1"]')
        frames()
        assert c.eval("times()[1]") == data["timeline"]["shots"][2]["start_ms"] + 350 + 80, "成片避开淡黑"
        assert c.eval("pixels()[1][1] > 110")
        click('[data-ct-side="right"] [data-ct-open]')
        wait(f"q('#sw-review-target')?.dataset.reviewJob==='{jobs[2]}'", "从详情进入来源镜头")
        click("#sw-back")
        wait(f"location.hash==='#composition/0/a{cid}' && q('#ct-pair')?.selectedIndex===1", "返回原成片详情和切点")
        frames()
        click('[data-ct-step="-1"]')
        frames()
        click('[data-ct-side="right"] [data-ct-seek]')
        wait("q('.ct-dialog').hidden && Math.round(q('.cp-video').currentTime*1000)===1380", "定位成片")
        click("[data-review-composition]")
        wait("q('.ri-count')?.textContent==='暂无' && q('[data-issue-screen] video')?.readyState>=2", "审核播放器")
        c.eval("window.player=q('[data-issue-screen] video');player.currentTime=.35")
        click("[data-continuity]")
        frames()
        assert c.eval("player.currentTime===.35 && player.isConnected && times().join() === '920,1380'")
        c.eval(f"change('#ct-group','{prop}')")
        frames()
        click('[data-ct-side="left"] [data-ct-open]')
        wait(f"q('#sw-review-target')?.dataset.reviewJob==='{jobs[0]}'", "进入来源镜头版本")
        click("#sw-back")
        wait(f"location.hash==='#review/1/a{jid}' && q('#ct-group')?.value==='{prop}'", "返回原成片和分组")
        frames()
        print("通过 · 叠化前后纯画面、成片定位、取帧保留原播放器和版本回跳", flush=True)

        wait("q('.ri-count')?.textContent==='暂无' && q('[data-issue-screen] video').readyState>=2", "标注就绪")
        c.eval("""change('[data-ct-side="left"] input',25)""")
        frames()
        assert c.eval("times()[0]") == 250
        click('[data-ct-side="left"] [data-ct-issue]')
        wait("visible(q('.ri-layer')) && document.activeElement===q('.ri-layer')", "第一个点选层获焦")
        assert c.eval("q('.ri-editor [name=start]').valueAsNumber===.25 && q('.ri-editor textarea').value.includes('红伞')")
        c.eval("q('.ri-editor textarea').value='尚未保存'")
        click("[data-continuity]")
        frames()
        click('[data-ct-side="right"] [data-ct-issue]')
        assert c.eval("q('#ct-alert').textContent.includes('草稿')")
        press(c, "Escape")
        wait("q('.ct-dialog').hidden", "退出跨镜检查")
        assert c.eval("q('.ri-editor textarea')?.value==='尚未保存'"), "关对照窗保留标注草稿"
        c.eval("q('.ri-layer').click()")
        click(".ri-editor [type=submit]")
        wait("visible(q('[data-ri-locate]'))", "保存问题")
        item, = bc.api(f"/api/jobs/{jid}/review-issues", token)["items"]
        assert item["start_ms"] == 250 and item["current"] and item["job_id"] == jid
        assert not bc.api(f"/api/jobs/{jid}/review", token)["signatures"]
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("通过 · 指定位置移交、草稿保护、保存绑定成片且不签字", flush=True)
        assert c.eval("""import('/js/continuity-plan.js').then(({planContinuity,compositionShots})=>{
          const old=compositionShots({timeline:{shots:[
            {shot_id:1,duration_ms:1000}, {shot_id:2,duration_ms:1000,transition:'crossfade'}
          ]}});
          const legacy=planContinuity(old);
          const ref=id=>({id,name:'同名'});
          const now=planContinuity([{id:1,assets:[ref(1)]},{id:2,missing:true,assets:[ref(2)]},
            {id:3,stale:true,assets:[ref(1)]}]);
          return !legacy.complete && !legacy.recurring.length && old[0].endMs===750 && old[1].startMs===1000
            && now.cuts.length===2 && now.cuts.every(p=>p.left.missing || p.right.missing)
            && now.recurring.length===1 && now.recurring[0].pairs[0].gap===1 && now.attention.length===3;
        })"""), "旧版时间线、缺镜、同名资产与变更来源"
        print("通过 · 旧版时间线、缺镜、同名资产与变更来源", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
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
