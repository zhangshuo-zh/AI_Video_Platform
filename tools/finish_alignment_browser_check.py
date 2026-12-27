"""隔离空库，用同一版成片实测音频登记、审核表列、成片对照与交付布局。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc
from final_review_browser_check import seed

SIZES = (1440, 820, 390, 320, 1024, 2560)
CSS = "css/studio-finish.css"
MUTATIONS = {
    "columns": (
        "js/views/review.js",
        '<td class="num r">${q.signed}',
        '<td class="num">${q.signed}',
        "表头与数值",
    ),
    "checkbox": (
        "js/views/review.js",
        'type="checkbox" data-pick=',
        'type="checkbox" class="ctl" data-pick=',
        "审核勾选框",
    ),
    "audio": (
        CSS,
        ".view .audio-new > .row :is(.ctl,.fv-pick-btn,#audio-add),\n.view .cp-detail",
        ".view .cp-detail",
        "登记等高",
    ),
    "compare": (
        CSS,
        "label {display:flex;align-items:center;gap:6px;white-space:nowrap}",
        "label {display:grid}",
        "对照与刷新",
    ),
    "delivery": (
        "css/delivery-center.css",
        ".ship-line:has([data-ship-refresh])",
        ".ship-line:has([data-disabled])",
        "交付操作行",
    ),
    "review": (
        "css/review-center.css",
        ".rv-tools:has([data-rv-play])",
        ".rv-tools:has([data-disabled])",
        "审片定位",
    ),
}

MEASURE = """
(async () => {
  await document.fonts.ready;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const page=document.body.dataset.view, desk=!!q('.view.on.prep-page'), phone=innerWidth<=580;
  const box=e=>e.getBoundingClientRect();
  const field=s=>q(s).closest('.fv-pick')?.querySelector('.fv-pick-btn') || q(s);
  const rect=e=>[box(e).left,box(e).top,box(e).width,box(e).height].map(Math.round);
  const delta=values=>Math.max(...values)-Math.min(...values);
  const even=items=>delta(items.map(e=>box(e).height))<=1;
  const row=items=>even(items) && delta(items.map(e=>box(e).top))<=1 &&
    items.every((e,i)=>!i || box(e).left>=box(items[i-1]).right+4);
  const grid=([a,b,c,d])=>row([a,b]) && row([c,d]) && box(c).top>=box(a).bottom+4 &&
    Math.abs(box(a).left-box(c).left)<=1 && Math.abs(box(b).left-box(d).left)<=1 &&
    delta([a,b,c,d].map(e=>box(e).width))<=1;
  const result={}, checks={}, docs=q('table[data-records=docs]');
  const root=q('.view.on');
  checks['页面无溢出']=root.scrollWidth<=root.clientWidth+1 &&
    document.documentElement.scrollWidth<=innerWidth+1;
  if(page==='audio'){
    const form=['#audio-kind','#audio-ep','#audio-shot','#audio-speaker','#audio-text','#audio-add'].map(field);
    result.form=form.map(rect);
    checks['登记等高']=even(form) && form.every(e=>box(e).height>0);
    const line=q('.audio-new>.row');
    checks['登记列宽']=line.scrollWidth<=line.clientWidth+1 && (!phone ||
      (grid(form) || (innerWidth<=370 && row(form.slice(0,2)) && row(form.slice(2,4)))) &&
      box(form[3]).width>=154 && [form[4],form[5]].every(e=>Math.abs(box(e).width-box(line).width)<=1));
    if(phone) {
      const actions=[...q('[data-audio-edit]').parentElement.querySelectorAll(':scope > .btn')];
      result.actions=actions.map(rect);
      checks['音频操作行']=actions.length===4 && grid(actions) &&
        actions.every(e=>box(e).height>=40 && e.scrollWidth<=e.clientWidth+1);
    }
  } else if(page==='composition'){
    const pair=[field('[data-cut-other]'),q('[data-cut-reload]')];
    result.compare=pair.map(rect);
    checks['对照与刷新']=row(pair);
    const play=['[data-cp-shot]','[data-cp-one]','[data-cp-neighbors]','[data-cp-mark]'].map(field);
    result.play=play.map(rect);
    checks['本镜定位']=phone ? grid([play[0].closest('label'),...play.slice(1)]) : row(play);
  } else if(docs){
    checks['文档签字值']=docs.tBodies[0].rows[0].cells[4].textContent.trim()==='0';
  } else if(page==='review' && desk){
    if(phone && innerWidth<=480) {
      const controls=qa('[data-rv-play],[data-rv-step]'), time=q('[data-rv-time]'), mark=q('[data-rv-in]');
      const notes=qa('.rv-transport [data-rv-note]');
      result.transport=[...controls,time,mark,...notes].map(rect);
      checks['审片定位']=controls.length===3 && row(controls) && delta(controls.map(e=>box(e).width))<=1 &&
        box(time).right+4<=box(mark).left && Math.abs(box(mark).right-box(controls[2]).right)<=1 &&
        notes.length===4 && row(notes) && [...controls,mark,...notes].every(e=>box(e).height>=40);
    }
  } else if(page==='review'){
    const pick=q('table[data-records=jobs] [data-pick]');
    const target=pick.closest('label')||pick;
    result.pick=rect(pick);
    result.target=rect(target);
    checks['审核勾选框']=box(pick).width===box(pick).height && box(pick).width>=(innerWidth<=860?24:15)
      && box(target).width>=24 && box(target).height>=24;
  } else if(page==='delivery'){
    const buttons=qa('.ship-gate .btn');
    result.actions=buttons.map(rect);
    checks['交付操作行']=buttons.length===3 && row(buttons) &&
      buttons.every(e=>e.scrollWidth<=e.clientWidth+1 && e.scrollHeight<=e.clientHeight+1) &&
      (innerWidth>420 || (delta(buttons.map(e=>box(e).width))<=1 && box(buttons[0]).height>=40));
    const cards=qa('.ship-layout>.card');
    result.cards=cards.map(rect);
    checks['交付卡片']=cards.length===3 && (innerWidth>1170 ? row(cards)
      : innerWidth>840 ? row(cards.slice(1)) && Math.abs(box(cards[0]).left-box(cards[1]).left)<=1 &&
          Math.abs(box(cards[0]).right-box(cards[2]).right)<=1
      : delta(cards.map(e=>box(e).left))<=1 && delta(cards.map(e=>box(e).right))<=1);
  }
  // 标题和数值均取文字边界，避免仅测同一列的单元格宽度而漏掉左右对齐错位。
  if(innerWidth>860 && (docs || (!desk && (page==='review'||page==='composition')))){
    const right=e=>{const range=document.createRange();range.selectNodeContents(e);return range.getBoundingClientRect().right};
    const table=docs || q(page==='review'?'[data-records=jobs]':'[data-records=cuts]');
    result.edges=(docs?[4]:page==='review'?[2,4]:[7]).map(i=>Math.max(...[...table.tBodies[0].rows].map(
      tr=>Math.abs(right(tr.cells[i])-right(table.tHead.rows[0].cells[i])))));
    checks['表头与数值']=Math.max(...result.edges)<=1;
  }
  return {result,failed:Object.keys(checks).filter(k=>!checks[k]),errors:window.__errs};
})()
"""


def run(c, token, desk, theme, screenshots):
    import worker

    pid, _, eid = seed(token)
    project = f"/api/projects/{pid}"
    sid = bc.api(f"/api/episodes/{eid}/shots", token)[0]["id"]
    payload = {
        "episode_id": eid,
        "fps": 24,
        "width": 640,
        "height": 360,
        "source_audio": "off",
        "audio_gains_db": {},
    }
    digest = bc.api(project + "/composition-plan", token, "POST", payload)["digest"]
    comp = bc.api(
        project + "/compositions",
        token,
        "POST",
        dict(payload, expected_timeline=digest),
    )
    assert worker.run_once("finish-geometry") == comp["job_id"]
    bc.api(
        project + "/documents",
        token,
        "POST",
        {"kind": "novel", "title": "海边·雨歇", "content": "海面泛起了白色的雾。"},
    )
    bc.api(
        project + "/audio-clips",
        token,
        "POST",
        {
            "episode_id": eid,
            "shot_id": sid,
            "kind": "dialogue",
            "speaker": "听澜",
            "text": "海上的灯在雾里亮起来了。",
        },
    )
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + "/#audio/0")
    assert bc.wait_for(c, "!!q('#audio-text')"), c.eval("[location.hash,window.__errs]")
    assert c.eval("document.documentElement.dataset.theme") == theme
    assert c.eval("!!q('.au-desk')") == desk
    failures = []
    routes = (
        ("audio", {}, "[data-audio-edit]"),
        ("composition", {"param": str(comp["id"])}, "[data-cut-summary]"),
        ("review", {"sub": 0}, "[data-review-doc]"),
        (
            "review",
            {"sub": 1},
            "[data-rv-in]" if desk else "[data-records=jobs] input[data-pick]",
        ),
        ("delivery", {}, "[data-ship-checks] .chip"),
    )
    for page, opts, selector in routes:
        if page != "audio":
            assert c.eval(f"""(async()=>{{const {{renderView}}=await import('/js/router.js');
              return await renderView('{page}',{json.dumps(opts)})}})()"""), page
        assert bc.wait_for(
            c, f"document.body.dataset.view==='{page}' && !!q('{selector}')"
        ), (
            page,
            c.eval(
                "[location.hash,window.__errs,q('.view.on')?.innerText.slice(0,280)]"
            ),
        )
        label = "review-doc" if page == "review" and opts["sub"] == 0 else page
        # 同一张表单从宽屏切换到手机再还原，复验自绘下拉能否解除首次测得的尺寸。
        for width in SIZES:
            bc.viewport(c, width, 980 if width >= 1024 else 1100)
            values = c.eval(MEASURE)
            print(label, width, json.dumps(values, ensure_ascii=False), flush=True)
            assert not values["errors"], values
            failures.extend((label, width, key) for key in values["failed"])
            bc.capture(c, screenshots, f"{width}-{label}", delay=0)
        if label == "review" and not desk:
            for expected in ("true", "false"):
                c.eval(
                    "q('[data-records=jobs] :is(label:has([data-pick]),[data-pick])').click()"
                )
                assert bc.wait_for(
                    c, f"q('[data-records=jobs] [data-pick]')?.checked === {expected}"
                ), "审核队列选择与取消"
    return failures, len(routes) * len(SIZES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--mutation", choices=MUTATIONS)
    choice.add_argument("--frontend", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--desk", action="store_true")
    parser.add_argument("--night", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("禁止跳过断言")
    theme = "night" if args.night else "day"
    init = bc.FORM_RECORDER + f"localStorage.setItem('fv.theme','{theme}');"
    desk = args.desk or args.mutation == "review"
    flag = str(int(desk))
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=flag,
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE=flag,
        FASTVIDEO_AUTO_START_WORKER="0",
    )
    mutation = MUTATIONS.get(args.mutation)
    source = (
        bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(args.frontend)
    )
    with (
        source as frontend,
        bc.isolated_browser(init, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        failures, count = run(c, token, desk, theme, args.screenshots)
    if mutation:
        assert {issue[-1] for issue in failures} == {mutation[3]}, failures
        print("指定断言识别了变异", *failures)
    else:
        assert not failures, failures
        print(
            "后期页内排版通过",
            theme,
            "工作区" if desk else "列表",
            count,
            "个实测页面",
        )


if __name__ == "__main__":
    main()
