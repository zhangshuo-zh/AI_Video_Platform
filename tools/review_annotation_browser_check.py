"""审核问题标注与返工回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = desk.RECORD.replace(
    "p.startsWith('/api/jobs')",
    r"p.startsWith('/api/jobs')&&!/^\/api\/jobs\/\d+\/review-issues(\/\d+)?$/.test(p)",
)


def seed(token, samples):
    import desktop_workspace_browser_check as cinema

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    version = bc.api("/api/jobs/4/review", token)["base_version"]
    url = "/api/jobs/4/review-issues"
    for i, note in enumerate(
        (
            "耳坠随转身穿过发丝，核对轮廓。",
            "海面高光跳动，检查相邻帧。",
            "衣领纹样与前镜不连续。",
            "发梢与肩线边缘已衔接。",
            "瞳孔倒影在回眸时偏移。",
        ),
        1,
    ):
        data = dict(
            base_version=version,
            artifact_index=0,
            start_ms=i * 200,
            end_ms=i * 200 + 150,
            x=0.42 + i * 0.03,
            y=0.38,
            note=note,
        )
        if i in (1, 2):
            data.update(assignee_id=bc.mc._admin_id())
        bc.api(url, token, "POST", data)
    bc.api(url + "/4", token, "PATCH", dict(action="resolve", revision=1))
    bc.api(url + "/2", token, "PATCH", dict(action="dispatch", revision=1, shot_ids=[4]))


def multi(token):
    """同一作业有两件视频，各有一条未处理意见。"""
    import jobfiles
    from repositories.jobs import jobs

    uid = bc.mc._admin_id()
    jid = jobs.create(
        dict(
            project_id=1,
            episode_id=1,
            shot_id=6,
            capability="video",
            kind="video_local",
            execution_mode="local",
            provider_code="mock",
            model_code="mock-1",
            adapter_version="mock",
            prompt_snapshot="两件",
            params={},
            input_refs=[],
            created_by=uid,
        )
    )["id"]
    assert jobs.claim_next("annotation", 60)["id"] == jid
    _, folder = jobfiles.ensure_dirs(jid)
    files = []
    for i in (5, 6):
        path = folder / f"{i}.mp4"
        src = jobfiles.artifact_at(jobs.get(i)["result_paths_json"], 0)
        shutil.copyfile(src, path)
        files.append(jobfiles.relative(path))
    jobs.succeed(jid, "annotation", "", files, 10)
    version = bc.api(f"/api/jobs/{jid}/review", token)["base_version"]
    for index, note in enumerate(("第一件", "第二件")):
        bc.api(
            f"/api/jobs/{jid}/review-issues",
            token,
            "POST",
            dict(base_version=version, artifact_index=index, start_ms=100, x=0.5, y=0.5, note=note),
        )
    return jid


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),q('.ri-panel')?.innerText?.slice(0,380), q('.iw-dialog')?.innerText?.slice(0,220)]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, val, event="change"):
            js(
                f"(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(val))};s.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
            )

        def snap(label):
            if shots:
                bc.capture(
                    c, shots, "标注-" + ("改前-" if old else "改后-") + str(label), delay=500
                )

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#review/1/a4")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.ri-panel')")
        js("q('.ri-panel').open=true")
        test(
            "标注就绪",
            "visible(q('[data-ri-locate]')) && q('[data-issue-screen] video')?.readyState>=2",
        )
        click('[data-ri-id="1"] [data-ri-locate]')
        test(
            "定位原问题", "visible(q('.ri-pin')) && q('[data-issue-screen] video').currentTime===.2"
        )

        def scroll():
            js("q('.ri-panel').scrollIntoView({block:'start'})")

        scroll()
        if not old:
            test("桌面按钮不拆字", "[...qa('.ri-actions .btn')].every(x=>x.offsetHeight<=40)")
        snap("问题")
        click('[data-ri-id="1"] [data-ri-work]')
        test("返工就绪", "visible(q('[data-iw-dispatch]'))")
        snap("返工")
        if old:
            return
        test(
            "待派发与返工数分开",
            "q('[data-iw-filter=pending]')?.innerText.includes('3')&&q('[data-iw-filter=dispatched]').innerText.includes('1')",
        )
        click('[data-iw-item="1"] input[data-iw-shot]')
        click("[data-iw-filter=dispatched]")
        test(
            "只看返工中",
            "qa('.iw-card').length===1 && q('.iw-card').dataset.iwItem==='2' && q('.iw-steps [aria-current]').textContent==='返工中'",
        )
        click("[data-iw-filter=mine]")
        test(
            "筛选切换后保留人工范围",
            "qa('.iw-card').length===2 && q('[data-iw-dispatch]').disabled",
        )
        setval("[data-iw-search]", "#1", "input")
        test("编号精确查找", "qa('.iw-card').length===1 && q('.iw-card').dataset.iwItem==='1'")
        setval("[data-iw-search]", "不匹配内容", "input")
        test("空结果可恢复", "visible(q('[data-iw-reset]'))")
        click("[data-iw-reset]")
        test("全部问题", "qa('.iw-card').length===5 && q('[data-iw-dispatch]').disabled")
        js("window.offline='/api/episodes/1/issue-work'")
        click("[data-iw-refresh]")
        test(
            "返工读取异常不误用旧数据",
            "q('.iw-status').classList.contains('iw-error') && !q('.iw-card')",
        )
        js("window.offline=''")
        click("[data-iw-refresh]")
        test(
            "刷新后保留人工范围", "visible(q('[data-iw-shot]')) && q('[data-iw-dispatch]').disabled"
        )
        click('[data-iw-item="1"] input[data-iw-shot]')
        test("恢复待派发状态", "visible(q('[data-iw-dispatch]'))")
        js("""(async()=>{window.annotationStore=(await import('/js/store.js')).store;
          window.permissionsBefore=annotationStore.permissions;
          annotationStore.permissions=permissionsBefore.filter(p=>p!=='review:sign');return true})()""")
        click("[data-iw-dispatch]")
        test(
            "签字权限收回拦截派发",
            "q('.iw-status').textContent.includes('权限')&&!sent.some(([p])=>p.includes('/review-issues'))",
        )
        js("annotationStore.permissions=permissionsBefore;true")
        click("[data-iw-close]")
        test(
            "显示问题和当前时码",
            "visible(q('.ri-locator')) && q('.ri-locator').innerText.includes('耳坠')&& q('.ri-locator').innerText.includes('0:00.200')",
        )
        click("[data-ri-later]")
        test(
            "片下逐条定位",
            "q('.ri-selected')?.dataset.riId==='2' && q('[data-issue-screen] video').currentTime===.4",
        )
        click("[data-ri-detail]")
        test("返回当前卡片", "document.activeElement.closest('.ri-row')?.dataset.riId==='2'")
        setval("[data-ri-filter]", "active")
        click("[data-ri-next]")
        click("[data-ri-next]")
        test(
            "仅待处理且按时码前进",
            "qa('.ri-row:not([hidden])').length===4&&q('.ri-selected')?.dataset.riId==='5'",
        )
        setval("[data-ri-search]", "衣领", "input")
        test(
            "正文检索清除旧标记",
            "qa('.ri-row:not([hidden])').length===1 && q('.ri-pin').hidden && q('.ri-locator').hidden",
        )
        click("[data-ri-prev]")
        test(
            "命中筛选结果",
            "q('.ri-selected')?.dataset.riId==='3' && q('[data-issue-screen] video').currentTime===.6",
        )
        setval("[data-ri-search]", "未找到", "input")
        click(".ri-empty button")
        test(
            "清空搜索和范围",
            "qa('.ri-row:not([hidden])').length===5 && q('[data-ri-filter]').value==='all'",
        )
        click('[data-ri-id="1"] [data-ri-locate]')
        js("q('[data-rv-screen]').scrollIntoView({block:'start'})")
        snap("定位")
        for w, h, theme in (
            (2560, 1440, "day"),
            (1280, 800, "night"),
            (1024, 768, "day"),
            (844, 390, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 640, "day"),
        ):
            lib.size(c, w, h, theme)
            scroll()
            test(
                f"{w} 问题布局",
                "[q('.ri-panel'),q('.ri-finder'),q('.ri-locator'), ...qa('.ri-row')].every(x=>x.scrollWidth<=x.clientWidth+1)",
            )
            if w in (390, 820):
                snap("问题-" + str(w))
            if w <= 860:
                lib.tap(c, "[data-ri-next]")
                test(
                    f"{w} 触控定位",
                    "visible(q('.ri-locator'))&&q('.ri-selected').dataset.riId==='2'",
                )
                lib.tap(c, "[data-ri-earlier]")
                lib.tap(c, "[data-ri-detail]")
                lib.tap(c, '[data-ri-id="1"] [data-ri-work]')
            else:
                click('[data-ri-id="1"] [data-ri-work]')
            test(
                f"{w} 返工布局",
                "visible(q('[data-iw-dispatch]')) && [q('.iw-dialog .modal-body'),q('.iw-find'), q('.iw-groups'), q('.iw-steps'),...qa('.iw-card')].every(x=>x.scrollWidth<=x.clientWidth+1)",
            )
            if w in (390, 1280):
                snap("返工-" + str(w))
            if w <= 860:
                lib.tap(c, "[data-iw-close]")
            else:
                click("[data-iw-close]")
            test(f"{w} 可关闭", "!q('.iw-dialog')")
        lib.size(c, 390, 844, "night")
        lib.tap(c, "[data-ri-add]")
        test("手机标记可达", "visible(q('.ri-layer')) && visible(q('[data-ri-adjust]'))")
        lib.tap(c, ".ri-layer")
        setval(".ri-editor textarea", "耳坠的光斑与发丝重合，核对运动方向。", "input")
        setval(".ri-editor [name=start]", 0.95)
        setval(".ri-editor [name=end]", 1.4)
        test("改起点同步画面", "q('[data-issue-screen] video').currentTime===.95")
        test(
            "手机编辑区无溢出",
            "[q('.ri-editor form'),...qa('.ri-editor .ri-toolbar')].every(x=>x.scrollWidth<=x.clientWidth+1)",
        )
        js("q('.rv-versions').scrollIntoView({block:'start'})")
        snap("编辑-390")
        lib.tap(c, "[data-ri-adjust]")
        test(
            "手机再次调整位置保留描述",
            "document.activeElement===q('.ri-layer')&&q('.ri-editor textarea').value.includes('耳坠')",
        )
        lib.tap(c, "[data-ri-cancel]")
        lib.size(c, 1440, 900)
        click("[data-ri-add]")
        test("开启位置标注", "visible(q('.ri-layer')) && visible(q('.ri-editor textarea'))")
        click(".ri-layer")
        setval(".ri-editor textarea", "  ", "input")
        submit = ".ri-editor [type=submit]"
        click(submit)
        test(
            "不能保存全空格",
            "document.activeElement===q('.ri-editor textarea') && q('.ri-message').textContent.includes('请简要')",
        )
        setval(".ri-editor textarea", "肩线在逆光处短暂出现双轮廓。", "input")
        setval(".ri-editor [name=start]", 0.4)
        setval(".ri-editor [name=end]", 0.4)
        click(submit)
        test(
            "拦截无效区间",
            "q('.ri-message').textContent.includes('终点应晚于起点') && !sent.some(([p])=>p.includes('/review-issues'))",
        )
        setval(".ri-editor [name=end]", 999)
        click(submit)
        test(
            "拦截越界区间",
            "q('.ri-message').textContent.includes('时间超出')&&!sent.some(([p])=>p.includes('/review-issues'))",
        )
        setval(".ri-editor [name=end]", 0.7)
        js("annotationStore.permissions=permissionsBefore.filter(p=>p!=='review:sign');true")
        click(submit)
        test(
            "签字权限收回保留草稿",
            "q('.ri-message').textContent.includes('权限') && q('.ri-editor textarea').value.includes('双轮廓') && !sent.some(([p])=>p.includes('/review-issues'))",
        )
        js("annotationStore.permissions=permissionsBefore;true")
        js("window.offline='/api/jobs/4/review-issues'")
        click(submit)
        test(
            "网络异常保留草稿",
            "visible(q('[data-ri-reload]'))&&q('.ri-editor textarea').value.includes('双轮廓')&&q('.ri-editor [name=end]').value==='0.7'",
        )
        js("window.offline=''")
        click("[data-ri-reload]")
        test(
            "恢复读取继续编辑",
            "!q('.ri-panel').hasAttribute('aria-busy') && q('.ri-editor textarea').value.includes('双轮廓')",
        )
        js("window.hold='/api/jobs/4/review-issues';window.sent=[]")
        click(submit)
        click(submit)
        test(
            "连按只写入一次",
            "typeof resumeWrite==='function'&&sent.filter(([p])=>p===hold).length===1",
        )
        js("window.hold='';resumeWrite();true")
        test(
            "成功回读",
            "q('.ri-message').innerText.includes('问题已保存')&&!q('.ri-editor textarea')&&qa('.ri-row').length===6",
        )
        url = "/api/jobs/4/review-issues"
        actual = [i for i in bc.api(url, token)["items"] if "双轮廓" in i["note"]]
        assert len(actual) == 1 and (
            actual[0]["start_ms"],
            actual[0]["end_ms"],
            actual[0]["x"],
            actual[0]["y"],
        ) == (400, 700, 0.5, 0.5), actual
        bc.api(url + "/1", token, "PATCH", dict(action="resolve", revision=1))
        click('[data-ri-id="1"] [data-ri-state]')
        test(
            "修订冲突锁定旧操作",
            "visible(q('[data-ri-reload]'))&&q('[data-ri-add]').hidden&&!q('[data-ri-state]')",
        )
        click("[data-ri-reload]")
        test("回读新修订", "visible(q('[data-ri-state=reopen]'))&&!q('[data-ri-add]').hidden")
        test(
            "无浏览器异常或其他写入",
            "!window.__errs.length && sent.every(([p])=>p.startsWith('/api/jobs/4/review-issues'))",
        )

        click('[data-ri-id="3"] [data-ri-work]')
        test(
            "打开第三条意见",
            "visible(q('.iw-card[open] [data-iw-shot]'))&&q('.iw-card[open]').dataset.iwItem==='3'",
        )
        setval("[data-iw-search]", "待派发", "input")
        js("""q('[data-iw-item="3"]').open=true""")
        click('[data-iw-item="3"] [data-iw-dispatch]')
        test(
            "状态改变后仍可跟进派发的问题",
            "q('.iw-card[open]')?.dataset.iwItem==='3' && q('.iw-card[open]').dataset.state==='dispatched' && q('[data-iw-search]').value===''",
        )
        click("[data-iw-close]")
        test(
            "派发回读且不可直接解决",
            """!!q('[data-ri-id="3"][data-state=work]') && !q('[data-ri-id="3"] [data-ri-state]')""",
        )
        jid = multi(token)
        js(
            """(async()=>{
          const {api}=await import('/js/api.js');
          const {issuePanelHtml,bindReviewIssues}=await import('/js/review-issues.js');
          const job={...await api.jobReview(JOB),media_index:0};
          const host=document.createElement('div');
          host.id='multi-issue';
          document.body.append(host);
          host.innerHTML=issuePanelHtml(job,{preview:true,expanded:true});
          const ctl=new AbortController();
          const handle=bindReviewIssues(host,job,{signal:ctl.signal});
          await handle.ready;
          window.closeMulti=()=>{ctl.abort();host.remove()};
          return true;
        })()""".replace("JOB", str(jid))
        )
        test(
            "本件待处理数隔离",
            "q('#multi-issue .ri-count')?.innerText==='本件 1 待处理 · 其他件 1' && qa('#multi-issue [data-ri-locate]').length===1",
        )
        setval("#multi-issue [data-ri-filter]", "other")
        test(
            "其他件只读且不随本件定位",
            "q('#multi-issue .ri-row:not([hidden]) p').textContent==='第二件' && !q('#multi-issue .ri-row:not([hidden]) [data-ri-state]') && q('#multi-issue [data-ri-next]').disabled",
        )
        js("closeMulti();true")
        test(
            "多件读取后无浏览器异常或生成写入",
            "!window.__errs.length && sent.every(([p])=>p.startsWith('/api/jobs/4/review-issues'))",
        )


MUTATIONS = [
    (
        "js/issue-work.js",
        "choices.set(card.dataset.iwItem",
        "choices.delete(card.dataset.iwItem",
        "筛选切换后保留人工范围",
    ),
    (
        "js/issue-work.js",
        "if (!store.can('review:sign')) return report",
        "if (false) return report",
        "签字权限收回拦截派发",
    ),
    (
        "js/review-markers.js",
        "here(item) && !item.resolved_at",
        "here(item)",
        "仅待处理且按时码前进",
    ),
    (
        "js/review-issues.js",
        "payload.end_ms <= payload.start_ms",
        "payload.end_ms < payload.start_ms",
        "拦截无效区间",
    ),
    (
        "js/review-issues.js",
        "if (error.status === 409) conflict = true;",
        "conflict = false;",
        "修订冲突锁定旧操作",
    ),
    (
        "js/review-issues.js",
        "const pending = local.filter",
        "const pending = current.filter",
        "本件待处理数隔离",
    ),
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
