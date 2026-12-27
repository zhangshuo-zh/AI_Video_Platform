"""单集编排。隔离空库与服务，只预演和发起一次本地运行，不启动 Worker 或提交作业。"""

import argparse
import json
import os
import shutil
import tempfile
import time
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc


def seed(token):
    def post(path, **data):
        return bc.api(path, token, "POST", data)["id"]

    pid = post("/api/projects", name="潮汐异动", description="", tags=[])
    eid = post(f"/api/projects/{pid}/episodes", title="旧港灯塔")
    other = post(f"/api/projects/{pid}/episodes", title="新港日出")
    ids = [
        post(
            f"/api/episodes/{eid}/shots",
            summary=summary,
            prompt="海上雾气",
            duration=4,
            asset_ids=[],
        )
        for summary in ["岑听澜走下栈桥，远处灯塔闪烁。", "视线转向海面"]
        + [f"港口的微光 · {n}" for n in range(3, 24)]
        + ["汽笛响起，远景拉开。"]
    ]
    post(
        f"/api/episodes/{other}/shots",
        summary="空镜",
        prompt="",
        duration=4,
        asset_ids=[],
    )
    post(
        f"/api/projects/{pid}/documents",
        kind="script",
        episode_id=eid,
        title="旧港灯塔",
        content="汽笛声中，岑听澜走下栈桥。",
    )
    templates = {t["name"]: t["id"] for t in bc.api("/api/pipeline/templates", token)}
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return {
        "pid": pid,
        "eid": eid,
        "other": other,
        "ids": ids,
        "standard": templates["标准漫剧单集生产"],
        "partial": templates["图片预览生产"],
    }


def visit(c):
    def loader():
        return c.cmd("Page.getFrameTree")["frameTree"]["frame"]["loaderId"]

    old = loader()
    # 每轮热替换仅作用于临时副本，换查询串并等待新文档提交，避免复用上一轮模块。
    c.cmd("Page.navigate", url=f"{bc.BASE}/?plan_case={time.monotonic_ns()}#pipeline/1")
    deadline = time.monotonic() + 8
    while loader() == old:
        if time.monotonic() > deadline:
            raise AssertionError("编排页未加载")
        time.sleep(0.04)
    lib.wait(
        c, "document.readyState==='complete' && !!window.q && !!q('[data-new-run]')"
    )


def exercise(c, token, f, shots=None, before=False):
    js = c.eval
    visit(c)

    def check(name, cond):
        if not bc.wait_for(c, "Boolean(" + cond + ")", timeout=4):
            raise AssertionError(
                (
                    name,
                    js("""[location.hash,window.__errs,q('#pl-modal-err')?.textContent,
            q('#pl-modal .modal-body')?.innerText.slice(0,300)]"""),
                )
            )
        print("通过", name)

    def click(sel):
        js(f"q({json.dumps(sel)}).click()")

    def setval(sel, v, event="input"):
        js(
            f"(()=>{{const el=q({json.dumps(sel)});el.value={json.dumps(v)};el.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
        )

    def ready():
        lib.wait(c, "visible(q('#pl-modal [data-pl-ok]'))")

    def narrow_area(field):
        # 模拟软键盘仅缩小、平移视觉视口的浏览器。页面仍是 390 × 844。
        js("""window.mockArea=async height=>{
          for(const [key,value] of Object.entries({height,offsetTop:36})){
            if(height)Object.defineProperty(visualViewport,key,{value,configurable:true});
            else delete visualViewport[key];
          }
          visualViewport.dispatchEvent(new Event('resize'));
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        };mockArea(256)""")
        metrics = js(f"""(()=>{{
          const input=q('{field}'), box=q('#pl-modal .modal-body').getBoundingClientRect(), r=input.getBoundingClientRect();
          const btn=q('[data-pl-ok]').getBoundingClientRect();
          return [box.height,r.top-box.top,box.bottom-r.bottom,292-btn.bottom,document.activeElement===input];
        }})()""")
        print("可视高度 256", metrics)
        if not before:
            check(
                "模拟键盘弹出时耗时输入框和提交区仍在可视范围",
                json.dumps(metrics[0] >= 72 and min(metrics[1:4]) >= -1 and metrics[4]),
            )
        js("mockArea(0)")

    lib.size(c, 1440, 900)
    click(f'[data-new-run="{f["standard"]}"]')
    ready()
    click("[data-sequence=proof]")
    ready()
    click(f'[data-target-shot="{f["ids"][1]}"]')
    for w, h, theme in [
        (1440, 900, "day"),
        (1280, 800, "night"),
        (2560, 1440, "day"),
        (1024, 768, "night"),
        (820, 1180, "day"),
        (390, 844, "night"),
        (320, 568, "day"),
        (844, 390, "night"),
    ]:
        lib.size(c, w, h, theme)
        js("q('#pl-modal .modal-body').scrollTop=0")
        bc.capture(c, shots, f"编排-{'改前' if before else '改后'}-{w}")
        result = js("""(()=>{
          const box=q('#pl-modal .modal-box'), body=q('#pl-modal .modal-body'), btn=q('[data-pl-ok]').getBoundingClientRect();
          return [box.scrollWidth-box.clientWidth,body.scrollWidth-body.clientWidth,btn.bottom-innerHeight,body.clientHeight]
        })()""")
        print(w, result)
        if not before:
            check(
                f"{w} 弹窗、正文、提交按钮可用",
                json.dumps(max(result[:3]) <= 1 and result[3] >= 110),
            )
    if before:
        lib.size(c, 390, 844, "night")
        js(
            "q('[data-unit=shot_video]').scrollIntoView({block:'center',behavior:'instant'}); q('[data-unit=shot_video]').focus()"
        )
        narrow_area("[data-unit=shot_video]")
        return
    lib.size(c, 1440, 900)

    first, second, third, last = (f["ids"][i] for i in (0, 1, 2, -1))

    def shot(sid):
        return f'[data-target-shot="{sid}"]'

    def inc(sid):
        return f'[data-include="{sid}"]'

    def wait(sid):
        return f'[data-wait-for="{sid}"]'

    def node(key):
        return f'#pl-modal .flow-step[data-graph-key="{key}"]'

    def inview(selector):
        return f"""(()=>{{
           const r=q({json.dumps(selector)}).getBoundingClientRect(), area=q('#pl-modal .modal-body').getBoundingClientRect();
           return r.top>=area.top-1&&r.bottom<=area.bottom+1;
        }})()"""

    def select(selector, value):
        setval(selector, value, "change")

    check(
        "整集模板锁定全部镜头",
        "!q('[data-include]') && !q('[data-scope-one]') && qa('[data-target-shot]').length===24",
    )
    check(
        "首镜等待绑定审核节点",
        f"""q('#pl-modal .dep-neighbours [data-graph-key="review_shot#s{first}"]') &&
      q('[data-node-facts]').innerText.includes('24 次') && q('.flow-waits summary').innerText.includes('等待第 1 镜')""",
    )
    click(shot(third))
    check(
        "首镜预设不串行",
        f"""q('{wait(first)}').getAttribute('aria-pressed')==='true' && q('{wait(second)}').getAttribute('aria-pressed')==='false'""",
    )
    click(shot(first))
    check("下游禁选", f"""q('{wait(second)}').disabled""")
    click("[data-sequence=serial]")
    ready()
    click(shot(third))
    check(
        "串行仅等前镜",
        f"""q('{wait(second)}').getAttribute('aria-pressed')==='true' && !q('{wait(first)}').disabled &&
        q('{wait(first)}').getAttribute('aria-pressed')==='false'""",
    )
    # 模拟其他标签页换序后读到新镜号，服务端仍认可旧依赖边，但已不对应“逐镜串行”。
    js("""(async()=>{
      const {api}=await import('/js/api.js');
      const preview=api.pipelinePreview;
      api.pipelinePreview=async (...args)=>{
        api.pipelinePreview=preview;
        const data=await preview(...args);
        const rows=data.info.available_shots;
        [rows[0],rows[1]]=[rows[1],rows[0]];
        [rows[0].seq,rows[1].seq]=[rows[1].seq,rows[0].seq];
        return data;
      };
    })()""")
    click("[data-preview-again]")
    check(
        "重排后旧串行关系不可提交",
        "q('#pl-modal-err').innerText.includes('新镜号') && q('[data-pl-ok]').disabled",
    )
    click("[data-sequence=parallel]")
    ready()
    click("[data-sequence=serial]")
    ready()
    click(".flow-waits summary")
    click(wait(first))
    ready()
    check(
        "追加自定义等待",
        """q('.flow-waits').open && q('.flow-modes').innerText.includes('自定义') &&
        qa('#pl-modal .dep-neighbours [data-graph-key^="review_shot#"]').length===2""",
    )
    click(wait(first))
    ready()
    check(
        "解除等待保留原前镜",
        f"""qa('#pl-modal .dep-neighbours [data-graph-key^="review_shot#"]').length===1&&q('{wait(second)}').getAttribute('aria-pressed')==='true'""",
    )
    click(".flow-waits summary")
    setval("[data-find-shot]", "汽笛")
    check(
        "画面摘要定位末镜",
        f"qa('[data-scope-rail] .flow-shot:not([hidden])').length===1 && visible(q('{shot(last)}'))",
    )
    click(shot(last))
    check(
        "定位不更改制作范围",
        f"""q('.flow-focus').innerText.includes('汽笛') && q('[data-budget-cost]').innerText.includes('49 次作业')&&
         q('#pl-modal [data-current-node]').dataset.currentNode==='keyframe#s{last}'""",
    )
    setval("[data-find-shot]", "第 024 镜")
    check(
        "镜号精确匹配",
        f"qa('[data-scope-rail] .flow-shot:not([hidden])').length===1 && visible(q('{shot(last)}'))",
    )
    setval("[data-find-shot]", "空无一镜")
    check("无匹配能恢复", "visible(q('[data-empty-rail]'))")
    setval("[data-find-shot]", "")
    check(
        "清空搜索恢复全部",
        "qa('[data-scope-rail] .flow-shot:not([hidden])').length===24",
    )
    click(node("confirm_script"))
    check(
        "签字节点说明",
        """q('[data-node-kind=human_gate]')?.innerText.includes('审核中心') && !q('[data-set-unit]')""",
    )
    click(shot(last))
    click(node(f"shot_video#s{last}"))
    check(
        "视频节点关联正确耗时",
        """q('[data-node-kind=video_generate]') &&
      q('[data-set-unit]').dataset.setUnit==='shot_video' && q('[data-current-unit] input').dataset.unit==='shot_video'""",
    )
    lib.size(c, 390, 844, "night")
    click("[data-plan-jump=nodes]")
    check("移动端定位节点", inview("[data-node-facts]"))
    click("[data-set-unit]")
    check(
        "移动端定位视频秒数",
        inview("[data-unit=shot_video]")
        + "&& document.activeElement===q('[data-unit=shot_video]')",
    )
    bc.capture(c, shots, "编排-改后-移动试算")
    narrow_area("[data-unit=shot_video]")
    js("window.videoField=q('[data-unit=shot_video]')")
    setval("[data-unit=shot_video]", "1.2")
    check(
        "小数秒定位到实际错误",
        """q('[data-pl-ok]').disabled && q('[data-unit=shot_video]').getAttribute('aria-invalid')==='true' &&
       q('#pl-modal-err').innerText.includes('镜头视频生成每次秒数')""",
    )
    setval("[data-unit=shot_video]", "60")
    check(
        "修改立即撤销旧预演",
        "q('[data-pl-ok]').disabled && q('[data-plan-part=nodes]').inert",
    )
    ready()
    check(
        "估值回包保留输入节点和焦点",
        """videoField===q('[data-unit=shot_video]') && document.activeElement===videoField &&
         q('[data-budget-cost]').innerText.includes('25 次待估')""",
    )
    setval("[data-rate]", "0.001")
    check(
        "三位小数时租拒绝",
        "q('[data-pl-ok]').disabled && q('#pl-modal-err').innerText.includes('两位小数')",
    )
    select("#pl-ep", f["other"])
    lib.wait(c, "!q('#pl-pre').inert && !!q('#pl-pre .bad')")
    select("#pl-ep", f["eid"])
    check(
        "未修正时租跨集返回仍须修正",
        "q('[data-rate]')?.value==='0.001' && q('[data-pl-ok]').disabled && q('#pl-modal-err').innerText.includes('两位小数')",
    )
    setval("[data-unit=keyframe]", "80")
    setval("[data-unit=compose]", "240")
    setval("[data-rate]", "1.58")
    ready()
    check(
        "24 镜累计 3600 秒",
        "q('[data-budget-cost]').innerText.includes('1.58') && !q('[data-budget-cost]').innerText.includes('待估')",
    )
    click("[data-plan-jump=issues]")
    check("移动端定位预检", inview("#pl-pre b"))
    select("#pl-ep", f["other"])
    check(
        "无提示词拦截",
        "!q('#pl-pre').inert && q('#pl-pre .bad')?.innerText.includes('提示词') && q('[data-pl-ok]').disabled && !q('[data-rate]').value",
    )
    click("[data-plan-jump=issues]")
    bc.capture(c, shots, "编排-改后-预检")
    select("#pl-ep", f["eid"])
    ready()
    check(
        "切回分集保留当前预演草稿",
        "q('[data-rate]').value==='1.58' && q('[data-set-unit]').dataset.setUnit==='shot_video' && q('.flow-modes').innerText.includes('自定义')",
    )
    lib.size(c, 1440, 900)
    select("#pl-tpl", f["partial"])
    ready()
    check(
        "不同模板隔离",
        "q('[data-include]') && !q('[data-rate]').value && !q('[data-unit=keyframe]').value",
    )
    click(shot(second))
    click("[data-scope-one]")
    ready()
    check(
        "仅做当前镜保留最后一镜",
        f"""q('{inc(second)}').checked && q('{inc(second)}').disabled && qa('[data-include]:checked').length===1 &&
        q('[data-budget-cost]').innerText.includes('1 次作业') && !q('[data-sequence]')""",
    )
    click(inc(last))
    ready()
    click(shot(last))
    click("[data-sequence=proof]")
    ready()
    check(
        "局部首镜采用勾选第一镜",
        f"""q('{wait(second)}').getAttribute('aria-pressed')==='true' && q('#pl-modal .dep-neighbours [data-graph-key="review_keyframe#s{second}"]')""",
    )
    click("[data-scope-all]")
    ready()
    check(
        "全选重新计算首镜",
        f"""qa('[data-include]:checked').length===24 && q('{wait(first)}').getAttribute('aria-pressed')==='true'""",
    )
    bc.capture(c, shots, "编排-改后-范围")
    # 并行模式没有额外等待边，排除“镜号顺序已变”保护对迟到回包的二次拦截。
    click("[data-sequence=parallel]")
    ready()
    js("""(async()=>{
      const {api}=await import('/js/api.js');
      const preview=api.pipelinePreview;
      api.pipelinePreview=async (...args)=>{
        api.pipelinePreview=preview;
        const data=await preview(...args);
        await new Promise(resolve=>window.releaseOld=resolve);
        return data;
      };
    })()""")
    click(inc(third))
    lib.wait(c, "!!window.releaseOld")
    check("迟到预演期间禁止提交", "q('[data-pl-ok]').disabled")
    click(inc(first))
    ready()
    js(
        "releaseOld(); new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
    )
    check(
        "忽略迟到的旧范围试算",
        """q('#pl-modal [data-budget-cost]').innerText.includes('22 次作业') &&
       q('.flow-edit header').innerText.includes('22/24') && q('#pl-modal-err').innerText.startsWith('22 镜') &&
       q('[data-node-facts]').innerText.includes('22 次') && visible(q('[data-pl-ok]'))""",
    )
    select("#pl-tpl", f["standard"])
    ready()
    check(
        "回到标准模板保留时租和目标镜",
        f"q('[data-rate]').value==='1.58' && q('{shot(last)}').getAttribute('aria-pressed')==='true'",
    )
    js("""(async()=>{
      const {api}=await import('/js/api.js');
      const preview=api.pipelinePreview;
      api.pipelinePreview=async ()=>{
        api.pipelinePreview=preview;
        throw new Error('演练断网');
      };
    })()""")
    click("[data-preview-again]")
    check(
        "断网后不允许陈旧提交",
        "q('#pl-modal-err').innerText.includes('演练断网') && q('[data-pl-ok]').disabled && q('[data-rate]').value==='1.58'",
    )
    click("[data-preview-again]")
    ready()
    bc.capture(c, shots, "编排-改后-核算")
    js("""(async()=>{
      const {api}=await import('/js/api.js');
      const create=api.createPipelineRun;
      window.payloads=[];
      api.createPipelineRun=async(pid,body)=>{
        payloads.push(body);
        if(payloads.length===1) return {id:7,project_id:pid,episode_id:body.episode_id+1,template_id:body.template_id};
        if(payloads.length===2) throw new Error('测试回执超时');
        await new Promise(resolve=>window.runOnce=resolve);
        return create(pid,body);
      };
    })()""")
    click("[data-pl-ok]")
    check(
        "拒绝错集回执",
        """q('#pl-modal-err')?.innerText.includes('回执') && q('[data-pl-ok]').disabled && visible(q('#pl-modal'))""",
    )
    click("[data-preview-again]")
    ready()
    click("[data-pl-ok]")
    check(
        "同一编排重试复用提交键",
        """q('#pl-modal-err').innerText.includes('测试回执超时') && payloads.length===2 &&
        payloads[0].idempotency_key===payloads[1].idempotency_key""",
    )
    setval("[data-rate]", "2")
    ready()
    click("[data-pl-ok]")
    click("[data-pl-ok]")
    lib.wait(c, "!!window.runOnce")
    check(
        "更改编排使用新键且防连点",
        """payloads.length===3 && payloads[1].idempotency_key!==payloads[2].idempotency_key &&
        payloads[2].plan.hourly_fen===200 && payloads[2].preview_version && q('#pl-modal .modal-box').inert""",
    )
    js("runOnce()")
    check(
        "回到新建运行",
        "location.hash.includes('pipeline/0') && q('#pl-detail') && !window.__errs.length",
    )
    created = bc.api(f"/api/projects/{f['pid']}/pipeline/runs", token)
    assert (
        len(created) == 1
        and created[0]["episode_id"] == f["eid"]
        and created[0]["status"] == "waiting_review"
    ), created
    saved = bc.api("/api/pipeline/runs/" + str(created[0]["id"]), token)
    assert (
        saved["budget"]["hourly_fen"] == 200 and saved["budget"]["known_ms"] == 3600000
    )
    assert saved["plan"]["shot_dependencies"][str(last)] == [f["ids"][-2]]
    assert not any(n["job_id"] for n in saved["nodes"])
    print("通过 真实单次落库，停在文稿待审，未派发生成任务")

    lib.size(c, 390, 844, "night")
    click('#pl-detail .flow-step[data-graph-key^="keyframe#"]')
    js("""(()=>{
      const list=q('#pl-detail .flow-peers');
      list.scrollIntoView({block:'center',behavior:'instant'});
      list.scrollTop=list.scrollHeight;
      window.peerTop=list.getBoundingClientRect().top;
    })()""")
    click(f'#pl-detail .flow-peers [data-graph-key="keyframe#s{last}"]')
    check(
        "24 镜末项选中可见且外层不跳动",
        f"""(()=>{{
      const list=q('#pl-detail .flow-peers'), selected=list.querySelector('[aria-pressed=true]');
      const box=list.getBoundingClientRect(), row=selected.getBoundingClientRect();
      return document.activeElement===selected && selected.dataset.graphKey==='keyframe#s{last}' &&
        list.scrollHeight>list.clientHeight&&row.top>=box.top-1&&row.bottom<=box.bottom+1&&Math.abs(box.top-peerTop)<=1;
    }})()""",
    )
    bc.capture(c, shots, "编排-改后-末镜")
    click("#pl-detail .pl-next [data-pl-jump]")
    check(
        "从末镜返回待审节点",
        "q('#pl-detail [data-current-node]').dataset.currentNode==='confirm_script' && !!q('[data-current-detail] [data-go-review]') && !window.__errs.length",
    )


MUTATIONS = [
    (
        "pipeline-editor.js",
        "JSON.stringify(payload.plan.shot_dependencies) !==",
        "false && JSON.stringify(payload.plan.shot_dependencies) !==",
        "重排后旧串行关系不可提交",
    ),
    (
        "pipeline-editor.js",
        "mode === 'proof' ? ids[0] : ids[i]",
        "ids[i]",
        "首镜预设不串行",
    ),
    ("pipeline-plan.js", "s.seq !== Number(number[1])", "false", "镜号精确匹配"),
    (
        "pipeline-plan.js",
        "downstream.has(s.id) ? 'disabled",
        "false ? 'disabled",
        "下游禁选",
    ),
    (
        "pipeline-editor.js",
        "drafts.get(key)",
        "editorDraft()",
        "未修正时租跨集返回仍须修正",
    ),
    ("pipeline-editor.js", "request === index &&", "true &&", "忽略迟到的旧范围试算"),
    ("pipeline-editor.js", "view.episode_id !== episode_id", "false", "拒绝错集回执"),
    (
        "pipeline-editor.js",
        "pid, episode_id, template_id, plan }, 'pipeline'",
        "pid, episode_id, template_id }, 'pipeline'",
        "更改编排使用新键且防连点",
    ),
]


def run(front, args):
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "1"
    with bc.isolated_browser(lib.RECORD, frontend=front) as (c, token), closing(c.s):
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        fixture = seed(token)
        if args.mutations:
            for file, original, bad, expected in MUTATIONS:
                path = (front / "js/workspace" / file).resolve(strict=True)
                assert path.is_relative_to(front.resolve())
                clean = path.read_text()
                assert clean.count(original) == 1, original
                path.write_text(clean.replace(original, bad))
                try:
                    exercise(c, token, fixture)
                except AssertionError as exc:
                    if not exc.args or exc.args[0][0] != expected:
                        raise
                    print("精确拦截", expected)
                else:
                    raise AssertionError("漏拦 " + expected)
                finally:
                    path.write_text(clean)
        exercise(c, token, fixture, args.screenshots, bool(args.before))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutations", action="store_true")
    group.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutations:
        with tempfile.TemporaryDirectory(prefix="fv-plan-") as tmp:
            run(shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "frontend"), args)
    else:
        run(args.before, args)
