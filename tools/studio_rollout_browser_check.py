"""放映室跨页约定。临时空库、六镜无声色片、两个资产，不依赖交付目录。"""
import argparse
import json
from contextlib import closing, nullcontext

import desktop_workspace_browser_check as desk
import production_browser_check as bc

MUTATIONS = {
    "plan": ("js/cut-reel.js", "String(rows.indexOf(item))", "String(rows.indexOf(lead))", "待办目标"),
    "stage": ("js/production-queue.js", "sameTarget ? selected : stageTarget(rows, stage)", "stageTarget(rows, stage)", "阶段选镜"),
    "sub": ("js/util.js", "i === current ? 'aria-current=", "i === 2 || i === current ? 'aria-current=", "同模块子页"),
    "filter": ("js/views/generate.js", "stats.style.minHeight = `${stats.getBoundingClientRect().height}px`;",
               "stats.style.minHeight = '0px';", "筛选触点移动"),
}


def seed(token):
    from repositories.content import assets

    pid, _, shots = desk.seed(token)
    for i, name in enumerate(("海岸", "潮汐盘")):
        item = bc.api(f"/api/projects/{pid}/assets", token, "POST", {
            "kind": "prop" if i else "scene", "name": name, "scope": "project", "summary": name,
            "aliases": [], "tags": [], "consistency_prompt": "同一光源",
        })
        assets.add_image(item["id"], f"shots/{pid}/frame-{i}.png")
    return shots[3]


def run(c, token):
    sid, jid = seed(token)
    js = c.eval

    def check(label, predicate):
        if bc.wait_for(c, "Boolean(" + predicate + ")", timeout=8) is not True:
            raise AssertionError(label, js("[location.hash,window.__errs]"), predicate)
        assert not js("window.__errs.length"), js("window.__errs")
        print("通过", label, flush=True)

    def click(selector):
        sel = json.dumps(selector)
        check(selector, f"q({sel})?.getClientRects().length && !q({sel}).disabled")
        js(f"q({sel}).click()")

    def route(name, sub=0):
        js("(async()=>{const {renderView}=await import('/js/router.js');await renderView("
           + json.dumps(name) + ",{sub:" + str(sub) + ",param:undefined})})()")
        check(name, f"document.body.dataset.view==='{name}' && qa('#nav').length===1 && !q('.take-nav')")

    bc.viewport(c, 1710, 984)
    bc.mc.go(c, bc.BASE + "/#production")
    check("六镜", "qa('[data-cut-frame]').length===6 && q('[data-cut-frame=\"1\"]').ariaPressed==='true'")
    bc.viewport(c, 568, 320)
    check("横屏主操作", """(() => {
      const el=q('[data-plan-start]'),r=el.getBoundingClientRect();
      return r.top>=52 && r.bottom<=innerHeight &&
        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    })()""")
    bc.viewport(c, 1710, 984)
    click(f'[data-cut-frame="{sid}"]')
    check("参考帧", """q('.take-photo img')?.naturalWidth && q('.take-photo img').src.includes('frame-3.png')
          && q('.pt-lead').innerText.includes('逆光回眸') && qa('[data-cut-frame][aria-pressed=true]').length===1""")
    assert js(f"""q('[data-plan-start]').dataset.plan === q('[data-task-shot="{sid}"]').dataset.plan"""), "待办目标"
    click("[data-plan-start]")
    check("审核对应作业", f"""q('#sw-review-target')?.dataset.reviewJob==='{jid}' &&
        q('#sw-review-target video')?.currentSrc.includes('/api/jobs/{jid}/artifacts/') &&
        q('#sw-review-target video')?.readyState>=2 && q('[data-jsign=approved]').disabled""")
    click("[data-half]")
    click('[data-jog="1"]')
    check("同一播放器暂停微调", """q('#sw-review-target video').playbackRate===.5 &&
          q('#sw-review-target video').paused && Math.abs(q('#sw-review-target video').currentTime-.1)<.01
          && q('[data-jsign=approved]').disabled""")
    click("[data-v=production]")
    click(f'[data-cut-frame="{sid}"]')
    click('[data-plan-stage="review"]')
    check("进入阶段审核", "q('#sw-review-target')?.dataset.reviewJob")
    assert js("q('#sw-review-target').dataset.reviewJob") == str(jid), "阶段选镜"
    click("[data-v=assets]")
    check("资产对照入口", "qa('.lib-assets .asset-card').length===2 && q('#cut-compare')")
    click("#cut-compare")
    check("两张原图", """qa('dialog.cc[open] .cc-film img').length===2 &&
          qa('.cc-film img').every(im=>im.naturalWidth && !im.src.includes('thumb'))""")
    click(".cc [data-swap]")
    check("名称与原图一致", """q('.cc-film figure').dataset.id==='1' &&
          q('.cc-film figure img').src.includes('frame-0.png')""")
    click(".cc [data-close]")
    check("还焦", "!q('dialog.cc') && q('#cut-compare')===document.activeElement")
    route("writing")
    check("桌面页内入口", """qa('.sub-chip').length===3 && qa('.sub-chip').every(b=>b.offsetWidth) &&
        q('.sub-chip[aria-current]').dataset.sub==='0'""")
    assert not js("qa('.sub-chip')[2].hasAttribute('aria-current')"), "同模块子页"
    click('.sub-chip[data-sub="2"]')
    check("小说进入分镜", "location.hash==='#writing/2' && q('.cs-reader') && q('#nav [data-v=writing][aria-current]') && q('.sub-chip[aria-current]')?.dataset.sub==='2'")
    click('[data-pick-shot="1"]')
    click('[data-cs-index="3"]')
    check("定位不串改批选", f"""q('.cs-current')?.dataset.sid==='{sid}' &&
        q('.cs-time').innerText.includes('00:06.708') && q('[data-pick-shot="1"]:checked')
        && !q('[data-pick-shot="{sid}"]:checked')""")
    click("[data-v=generate]")
    check("当前页分布", "q('.cq-ring strong')?.innerText==='6' && qa('#gen-rows [data-job]').length===6")
    click("[data-cq-status=failed]")
    check("失败筛选", """q('#gen-status').value==='failed' && !q('#gen-rows [data-job]') &&
          q('#gen-stats').innerText.includes('0 当前匹配')""")
    click("[data-cq-status=succeeded]")
    check("恢复成功筛选", "q('#gen-status').value==='succeeded' && qa('#gen-rows [data-job]').length===6")
    bc.viewport(c, 390, 844)
    click(".take-filter")
    # 同一轮事件内读取请求刚发出时的位置，避免本机响应快、两次 CDP 读取之间漏掉跳动。
    for selector, value in [("#gen-status", "failed"), ("#gen-mode", "cloud")]:
        pending = js("""(([selector, value]) => {
            const y=()=>q('.take-filter').getBoundingClientRect().top;
            const before=y(), el=q(selector);
            el.value=value;
            el.dispatchEvent(new Event('change', {bubbles:true}));
            return [before, y(), q('#gen-stats').textContent.trim(), qa('#gen-rows [data-job]').length];
        })(""" + json.dumps([selector, value]) + ")")
        assert pending[2:] == ["", 0], pending
        check("空结果", """q('#gen-empty [data-clear-filters]') &&
              q('#gen-stats .gen-stat:nth-child(3) b')?.innerText==='0'""")
        settled = js("q('.take-filter').getBoundingClientRect().top")
        print("筛选按钮顶部", selector, pending[0], pending[1], settled, flush=True)
        assert max(abs(y - pending[0]) for y in (pending[1], settled)) < 0.5, "筛选触点移动"
    click(".take-filter")
    check("收起后两个条件", "q('.take-filter').innerText==='筛选 · 2'")
    bc.viewport(c, 1710, 984)
    route("system-config", 2)
    check("参数管理紧凑布局", """q('.ops-settings')?.dataset.studioDensity==='compact' &&
          q('.sub-chip[aria-current]')?.dataset.sub==='2' && q('#nav [aria-current]')?.dataset.v==='system-config'""")
    js("""(async()=>{const {store}=await import('/js/store.js');
      store.loadWorker=async()=>{store.workerError=null;store.worker={online:false,
        alerts:[{code:'worker_offline',text:'离线'},{code:'needs_attention',text:'待核对'}]}}})()""")
    route("overview")
    check("离线和作业告警并存", "qa('.gen-alerts').length===2 && qa('.gen-alerts [data-monitor-target]').length===1")
    click(".gen-alerts [data-job-status=needs_attention]")
    check("第二组告警可操作", "q('#gen-status')?.value==='needs_attention' && qa('#nav').length===1 && !q('.take-nav')")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutation", choices=MUTATIONS)
    mutation = MUTATIONS.get(parser.parse_args().mutation)
    source = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext()
    with source as frontend, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token), closing(c.s):
        try:
            run(c, token)
        except AssertionError as error:
            if not mutation or error.args != (mutation[3],):
                raise
            print("反向验证命中", mutation[3])
            return
        assert not mutation, "未识别错误关联"


if __name__ == "__main__":
    main()
