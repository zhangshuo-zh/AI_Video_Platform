"""镜头对比浏览器门禁。隔离库与本地夹具，不运行 Worker 或生成服务。"""

import argparse
import json
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import desktop_workspace_browser_check as cinema
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    bc.FORM_RECORDER
    + """
localStorage.setItem('fv.theme','day');
window.change=(sel,v,e='change')=>{const input=q(sel);input.value=v;input.dispatchEvent(new Event(e,{bubbles:true}));};
window.fit=sel=>qa(sel).length>0&&qa(sel).every(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1);
window.playable=()=>qa('.wb-ab-pane video').length===4&&qa('.wb-ab-pane video').every(v=>v.readyState>=2);
window.takeNote=side=>q('[data-pane='+side+'] [data-take-review]');
window.pair=()=>qa('.still-screen img').length===2&&qa('.still-screen img').every(i=>i.naturalWidth>0&&!i.hidden);
"""
)


def seed(token, *, trace_reviews=False):
    import jobfiles
    import services
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    def post(path, **data):
        return bc.api(path, token, "POST", data)["id"]

    pid = post("/api/projects", name="海上来信")
    eid = post(f"/api/projects/{pid}/episodes", title="潮汐异动")
    sid = post(f"/api/episodes/{eid}/shots", summary="岑听澜回眸，潮声渐近", duration=4)
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    uid = bc.mc._admin_id()
    pictures = Path("deliverables/岑听澜/CK2海岸六镜121104")
    videos = Path("deliverables/跨镜头一致性与返工验收-20261219/复跑/media")

    def take(kind, name, sources, anchor=None, parent=None):
        jid = jobs.create(
            dict(
                project_id=pid,
                episode_id=eid,
                shot_id=sid,
                capability=kind,
                kind="video_local" if kind == "video" else kind,
                execution_mode="local",
                provider_code="mock",
                model_code=name,
                adapter_version="mock",
                prompt_snapshot="回眸",
                params={},
                input_refs=[],
                created_by=uid,
                rework_of_job_id=parent,
            )
        )["id"]
        assert jobs.claim_next("compare", 60)["id"] == jid
        _, folder = jobfiles.ensure_dirs(jid)
        refs = []
        for src in sources:
            file = folder / src.name
            if src.name in ("notes.txt", "bad.png"):
                file.write_bytes(b"invalid")
            elif src.is_file():
                shutil.copyfile(src, file)
            elif kind == "video":
                cinema.ff(
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=teal:s=640x360:d=1.25",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    file,
                )
            else:
                cinema.ff("-f", "lavfi", "-i", "color=c=teal:s=640x360", "-frames:v", 1, file)
            refs.append(jobfiles.relative(file))
        jobs.succeed(jid, "compare", "", refs, 5)
        if anchor:
            reviews.upsert_sign(
                project_id=pid,
                target_kind=reviews.JOB,
                target_id=jid,
                gate_id=None,
                base_version=services.artifact_version(jobs.get(jid)),
                anchor=anchor,
                decision="approved",
                note="隔离库签字",
                user_id=uid,
            )
        return jid

    take("image", "归档", [Path("bad.png")])
    take("image", "中景", [pictures / "02-海风中景.png"])
    take(
        "image",
        "回眸",
        [Path("notes.txt"), pictures / "05-警觉回眸定稿.png", pictures / "05-警觉回眸复测.png"],
        "artifact:1",
    )
    pair = (take("video", "试拍", [videos / "tide0.mp4", videos / "tide1.mp4"], "artifact:1")
            if trace_reviews else take("video", "试拍", [videos / "tide0.mp4"]))
    base = take("video", "复核", [videos / "tide1.mp4"], "artifact")
    other = take("video", "候选", [videos / "tide2.mp4"])
    redo = take("video", "返工", [videos / "tide2.mp4"], parent=base)
    if not trace_reviews:
        return sid
    for jid, anchor, note in (
        (pair, "artifact:0", "仅退回首件"),
        (other, "artifact", "复查浪花 <b>边缘</b>"),
        (redo, "artifact", "同版本但凭据无效"),
    ):
        reviews.upsert_sign(
            project_id=pid, target_kind=reviews.JOB, target_id=jid, gate_id=None,
            base_version=services.artifact_version(jobs.get(jid)), anchor=anchor,
            decision="returned", note=note, user_id=uid,
            artifact_sha256_json="[]" if jid == redo else None,
        )
    return sid


def size(c, w, h, theme):
    lib.size(c, w, h, theme)
    c.eval("""(async()=>{
        const mod=await import('/js/pick.js');
        for (const dialog of qa('#sw-ab-modal,#sw-still-compare')) {
          if(document.documentElement.dataset.theme==='night') mod.applyPicks(dialog);
          else mod.restorePicks(dialog);
        }
    })()""")


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        sid = seed(token, trace_reviews=True)
        js = c.eval

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                q('.modal:not([hidden])')?.innerText.slice(0,420),q('#view-root')?.innerText.slice(0,330)]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            assert js(f"visible(q({json.dumps(selector)}))"), selector
            js(f"q({json.dumps(selector)}).click()")

        def snap(name):
            bc.capture(c, shots, "对比-" + ("改前-" if old else "改后-") + name, delay=550)

        lib.size(c, 1440, 900)
        bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
        test("工作台加载", "visible(q('[data-panel=preview]'))")
        click("[data-panel=preview]")
        test("视频对比入口", "visible(q('[data-open-cut]'))")
        click("[data-open-cut]")
        test("四路实片可读", "playable() && visible(q('#sw-ab-modal'))")
        snap("多候选")
        if not old:
            test("两侧意见长短不同仍对齐剪辑按钮", """(()=>{
              const [a,b]=qa('#sw-ab-modal [data-cut-focus]').map(el=>el.getBoundingClientRect());
              return a.width>0 && b.left>a.left && Math.abs(a.top-b.top)<1;
            })()""")
        size(c, 390, 844, "night")
        snap("手机多候选")
        if old:
            return
        checks(js, c, click, test, snap)
        conflicting_signs(c, sid, click, test, snap)
        compare_item(c, click, test, snap)


def compare_item(c, click, test, snap):
    js = c.eval
    js("change('#sw-review-version',4)")
    test("进入多件视频", "q('#sw-review-target')?.dataset.reviewJob==='4' && q('[data-review-file]')?.value==='1'")
    js("change('[data-review-file]',0)")
    test("选择退回件", """q('#sw-review-target video')?.src.endsWith('/artifacts/0') &&
        visible(q('#sw-ab-review'))""")
    click("#sw-ab-review")
    test("退回件不继承同作业其他件通过", """q('#sw-ab-vid-a').src.endsWith('/artifacts/0') &&
        takeNote('a')?.dataset.index==='0' && takeNote('a').dataset.decision==='returned' &&
        takeNote('a').innerText.includes('仅退回首件') && q('[data-pane=a] [data-adopt]').disabled""")
    snap("对比退回意见")


def conflicting_signs(c, sid, click, test, snap):
    """同一作业两张图分别通过，单件签字依然有效，但整组没有唯一可用件。"""
    import services
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    job = jobs.get(3)
    reviews.upsert_sign(
        project_id=job["project_id"], target_kind=reviews.JOB, target_id=3, gate_id=None,
        base_version=services.artifact_version(job), anchor="artifact:2",
        decision="approved", note="隔离库第二件通过", user_id=bc.mc._admin_id(),
    )
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")
    test("重读多件签字", "visible(q('[data-panel=review]'))")
    click("[data-panel=review]")
    test("重进审核", "!!q('#sw-review-version')")
    c.eval("change('#sw-review-version',3)")
    test("整组通过冲突未自动选件", """q('[data-review-file]')?.value==='' &&
        q('[data-review-reason]')?.textContent.includes('多件')""")
    c.eval("change('[data-review-file]',2)")
    test("保留单件签字", """q('#sw-review-target img')?.src.endsWith('/artifacts/2') &&
        q('[data-review-file]').selectedOptions[0].textContent.includes('通过')""")
    test("多件通过不能标为整组可用", """q('.sd-version .chip')?.textContent==='第 3 件 · 需复核' &&
        q('[data-review-reason]')?.textContent.includes('多件') && !window.__errs.length""")
    for width, height, theme in [(390, 844, "day"), (320, 568, "night")]:
        size(c, width, height, theme)
        test("多件版本与文件入口可读", """fit('.sd-version') && qa('.sd-version label').length===2 &&
            qa('.sd-version label').every(el=>el.querySelector('.fv-pick-btn,select:not([hidden])')?.offsetWidth>=116)
            && document.documentElement.scrollWidth<=innerWidth+1""")
        snap(f"多件签字冲突-{width}")


def checks(js, c, click, test, snap):
    test(
        "签字与返工原版对应",
        """q('#sw-ab-sel-a').value==='7' && q('#sw-ab-sel-b').value==='5' &&
        q('.take-info').textContent.includes('返工自 #5') && q('.take-info').textContent.includes('tide2.mp4') &&
        qa('[data-adopt]')[0].disabled && !qa('[data-adopt]')[1].disabled""",
    )
    test("对比只标明确来源", """takeNote('b')?.dataset.relation==='source' &&
        takeNote('b').dataset.job==='5' && takeNote('b').dataset.decision==='approved' &&
        takeNote('b').innerText.includes('隔离库签字') && q('#sw-ab-modal').dataset.comparesSource==='true'""")
    test("历史签字凭据无效不作当前意见", """takeNote('a')?.dataset.job==='7' &&
        takeNote('a').dataset.decision==='pending' && !takeNote('a').textContent.includes('同版本但凭据无效')""")
    test("通过件不显示另一件的退回", """takeNote('d')?.dataset.index==='1' &&
        takeNote('d').dataset.decision==='approved' && !takeNote('d').innerText.includes('仅退回首件')""")
    js("change('#sw-ab-sel-b',6)")
    test("换片后退回候选不是返工来源", """takeNote('b')?.dataset.job==='6' && takeNote('b').dataset.relation==='candidate' &&
        takeNote('b').dataset.decision==='returned' && takeNote('b').innerText.includes('复查浪花 <b>边缘</b>') &&
        !takeNote('b').querySelector('[data-take-note] b') && q('#sw-ab-modal').dataset.comparesSource==='false'""")
    js("change('#sw-ab-sel-b',5); change('#sw-ab-sel-a',6)")
    test("切换 A 后更新 B 来源", """takeNote('b')?.dataset.relation==='candidate' &&
        !takeNote('b').innerText.includes('复查浪花') && takeNote('a').dataset.decision==='returned'""")
    js("""(async()=>{const {store}=await import('/js/store.js');window.perms=store.permissions;
        store.permissions=perms.filter(x=>x!=='review:read'); change('#sw-ab-sel-a',7)})()""")
    test("撤销审核读取后清空意见", """qa('[data-take-review]').length===4 &&
        qa('[data-take-review]').every(el=>el.hidden && !el.textContent && !el.dataset.decision)""")
    js("""(async()=>{const {store}=await import('/js/store.js');store.permissions=perms;
        change('#sw-ab-sel-a',7)})()""")
    test("重新核对授权及原件", "playable() && takeNote('b')?.dataset.relation==='source'")
    test("图片关闭无解码", "qa('.still-screen img').length===0")
    test("手机夜间播放条无横溢", "fit('.wb-ab-bar') && visible(q('.wb-ab-bar .fv-pick-btn'))")
    lib.tap(c, "[data-jump-take=d]")
    test(
        "手机直达候选 D",
        "q('[data-pane=d] .cut-inspect').getBoundingClientRect().top >= q('.wb-ab-bar').getBoundingClientRect().bottom && q('[data-pane=d] .cut-inspect').getBoundingClientRect().bottom < innerHeight",
    )
    lib.tap(c, "[data-jump-take=edit]")
    test("手机直达剪点", "q('.cut-rail').getBoundingClientRect().bottom < innerHeight")
    for w, h, theme in [
        (320, 568, "day"),
        (844, 390, "night"),
        (820, 1180, "night"),
        (2560, 1440, "day"),
        (1280, 800, "night"),
        (1440, 900, "day"),
    ]:
        size(c, w, h, theme)
        test(
            f"视频无横溢 {w}",
            "fit('#sw-ab-modal .modal-body,#sw-ab-modal .wb-ab-pane,#sw-ab-modal .modal-actions')",
        )
    js("q('#sw-ab-modal .modal-body').scrollTop=0")
    js(
        """change('#sw-ab-seek',0.35,'input'); change('#sw-ab-sel-a',5); change('#sw-ab-sel-a',7); change('#sw-ab-seek',0.58,'input')"""
    )
    test(
        "连续换片只响应最后进度",
        "playable() && qa('.wb-ab-pane video').every(v=>Math.abs(v.currentTime-0.58)<0.05)",
    )
    js("""q('#sw-ab-vid-a').play=()=>new Promise((_,reject)=>window.late=reject);
      q('#sw-ab-toggle').click(); change('#sw-ab-sel-a',6); late(new Error('旧片')); delete q('#sw-ab-vid-a').play;""")
    test(
        "旧片晚到拒播不误报",
        "playable() && !q('[data-cut-status]').innerText.includes('失败') && q('#sw-ab-toggle').innerText==='同步播放'",
    )
    js("change('#sw-ab-sel-a',7)")
    test("切回原版保留时码", "playable() && Math.abs(q('#sw-ab-vid-a').currentTime-0.58)<0.08")
    js("q('#sw-ab-vid-b').src='data:video/mp4;base64,AA=='")
    test(
        "已签坏片不可采用",
        "visible(q('[data-pane=b] [data-take-retry]')) && q('[data-pane=b] [data-adopt]').disabled && q('#sw-ab-toggle').disabled",
    )
    click("[data-pane=b] [data-take-retry]")
    test(
        "重试恢复同一版本",
        "playable() && q('#sw-ab-sel-b').value==='5' && visible(q('[data-pane=b] [data-adopt]')) && q('#sw-ab-vid-b').src.endsWith('/artifacts/0')",
    )
    click("[data-pane=b] [data-adopt]")
    test(
        "签字采用可撤销",
        "q('[data-cut-status]').innerText.includes('已采用 #5') && visible(q('[data-cut-undo]'))",
    )
    click("[data-cut-undo]")
    test("撤销恢复自动选片", "q('[data-cut-status]').innerText.includes('已恢复自动选片')")
    js("window.oldPreview=q('#sw-ab-modal')")
    click("#sw-ab-close")
    test("应用选片刷新工作台", "!oldPreview.isConnected && visible(q('[data-panel=preview]'))")
    test("关键帧入口", "visible(q('.swi-links [data-open-stills]'))")
    click(".swi-links [data-open-stills]")
    test(
        "多件原下标与签字",
        """pair() && q('#sw-still-A').value==='3:1' && q('#sw-still-B').value==='3:2' &&
         qa('.still-screen img')[0].src.endsWith('/artifacts/1') && qa('.still-screen img')[1].src.endsWith('/artifacts/2') &&
         qa('[data-still-info]')[0].innerText.includes('已通过') && !qa('[data-still-info]')[1].innerText.includes('已通过')""",
    )
    snap("关键帧")
    click("[data-still-mode=wipe]")
    js("change('.still-range input',43,'input')")
    test(
        "叠图滑动对比",
        "getComputedStyle(q('[data-still-screen=B]')).clipPath.includes('43%') && q('[data-still-screen=B]').offsetTop===q('[data-still-screen=A]').offsetTop",
    )
    snap("叠图")
    for w, h, theme in [
        (2560, 1440, "night"),
        (1280, 800, "day"),
        (820, 1180, "night"),
        (844, 390, "day"),
        (320, 568, "day"),
        (390, 844, "night"),
    ]:
        size(c, w, h, theme)
        test(
            f"叠图无横溢 {w}",
            "fit('#sw-still-compare .modal-body,#sw-still-compare .still-picker,#sw-still-compare .modal-actions')",
        )
    snap("手机叠图")
    lib.tap(c, ".still-picker .fv-pick-btn")
    test(
        "夜间触控件号菜单在视区内",
        """qa('.fv-pick-list').some(el=>visible(el) &&
        el.getBoundingClientRect().bottom<=innerHeight+1 && el.getBoundingClientRect().right<=innerWidth+1 &&
        !el.closest('[inert]') && el.innerText.includes('第 3 件'))""",
    )
    lib.tap(c, ".still-picker .fv-pick-btn")
    test("收起菜单仍在关键帧对比", "pair() && !qa('.fv-pick-list').some(visible)")
    lib.tap(c, "[data-still-swap]")
    test(
        "交换图片与签字",
        "pair() && q('#sw-still-A').value==='3:2' && qa('[data-still-info]')[1].innerText.includes('已通过')",
    )
    js("change('#sw-still-A','3:1')")
    test("重复选件自动对调", "pair() && q('#sw-still-B').value==='3:2'")
    js("window.oldImage=q('.still-screen img'); change('#sw-still-A','2:0')")
    test("换图读入", "pair() && q('[data-still-info]').innerText.includes('中景')")
    js("oldImage.dispatchEvent(new Event('error'))")
    test(
        "旧图晚到失败不覆盖新图", "pair() && !visible(q('[data-still-retry]')) && q('.still-wipe')"
    )
    js("change('#sw-still-A','1:0')")
    test(
        "坏图停止叠放可重试",
        "visible(q('[data-still-retry]')) && !q('.still-wipe') && q('.still-range input').disabled",
    )
    click("[data-still-retry]")
    test("重试后保持坏件身份", "visible(q('[data-still-retry]')) && q('#sw-still-A').value==='1:0'")
    js("change('#sw-still-A','3:1')")
    test("换件恢复叠图", "pair() && q('.still-wipe') && q('.still-range input').value==='43'")
    lib.tap(c, "[data-still-mode=pair]")
    test(
        "手机并排无横溢",
        "fit('#sw-still-compare .modal-body,.still-grid') && !visible(q('.still-range input'))",
    )
    snap("手机关键帧")
    lib.tap(c, "[data-still-close]")
    test(
        "跨断点关闭回到收起的配置入口",
        "!q('.still-screen img') && document.activeElement.matches('.swi-toggle')",
    )
    lib.tap(c, ".swi-toggle")
    lib.tap(c, ".swi-links [data-open-stills]")
    test("手机配置再次进入对比", "pair()")
    lib.tap(c, "[data-still-close]")
    test(
        "关闭释放图片与焦点归还",
        "!q('.still-screen img') && document.activeElement.matches('[data-open-stills]')",
    )
    lib.tap(c, ".swi-toggle")
    click("[data-panel=review]")
    test(
        "进入审核",
        "visible(q('#sw-review-version')?.closest('.fv-pick') || q('#sw-review-version'))",
    )
    js("change('#sw-review-version',3)")
    test(
        "审核定位多件文件",
        "q('[data-review-file]') && visible(q('[data-review-file]').closest('.fv-pick') || q('[data-review-file]'))",
    )
    js("change('[data-review-file]',2)")
    test(
        "选中另一件",
        "q('#sw-review-target img')?.src.endsWith('/artifacts/2') && visible(q('#sw-panel-review [data-open-stills]'))",
    )
    lib.tap(c, "#sw-panel-review [data-open-stills]")
    test(
        "审核临时选件排首位且不继承签字",
        "pair() && q('#sw-still-A').value==='3:2' && !q('[data-still-info]').textContent.includes('已通过')",
    )
    lib.tap(c, "[data-still-close]")
    test(
        "对比不改变审核选择", "q('[data-review-file]').value==='2' && q('#sw-still-compare').hidden"
    )
    test("无脚本异常", "!window.__errs.length")


MUTATIONS = [
    (
        "js/shot-comparison.js",
        "for (const s of sides) seekMedia(s.video, t, signal);",
        "for (const s of sides) if (s.total) seekMedia(s.video, t, signal);",
        "连续换片只响应最后进度",
    ),
    ("js/shot-comparison.js", "if (playback !== run) return;", "", "旧片晚到拒播不误报"),
    ("js/workbench-stills.js", "j.media_index === f.index", "true", "多件原下标与签字"),
    ("js/workbench-stills.js", " || img.parentNode !== p.screen", "", "旧图晚到失败不覆盖新图"),
    (
        "js/workbench-stills.js",
        "if (current > 0) files.unshift",
        "if (false) files.unshift",
        "审核临时选件排首位且不继承签字",
    ),
    (
        "js/views/shot-workbench.js",
        "const needsReview = sign?.decision === 'approved' && target.block_reason;",
        "const needsReview = false;",
        "多件通过不能标为整组可用",
    ),
    (
        "css/shot-desk.css",
        ".sd-version:has(.review-file-picker) { display: grid;",
        ".sd-version:has(.review-file-picker) { display: flex;",
        "多件版本与文件入口可读",
    ),
    ("js/shot-comparison.js", "r.current === true && ", "", "历史签字凭据无效不作当前意见"),
    ("js/shot-comparison.js", "job.job_id === first.rework_of_job_id", "true", "换片后退回候选不是返工来源"),
    ("js/shot-comparison.js", "const item = 'artifact:' + index;", "const item = 'artifact:0';", "通过件不显示另一件的退回"),
    ("js/shot-comparison.js", "if (!store.can('review:read'))", "if (false)", "撤销审核读取后清空意见"),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        file, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(file, src, bad) as front:
            try:
                exercise(front)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots)
