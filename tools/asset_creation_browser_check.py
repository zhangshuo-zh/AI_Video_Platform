"""资产创作。临时数据库、真实采纳接口与本地图片，无 Worker，不提交生成。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_management_browser_check as library
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    library.RECORD
    + r"""
const upstream=window.fetch;
window.writes=[];
window.fetch=async(input,init={})=>{
 const u=new URL(input.url||input,location.href),p=u.pathname;
 if((init.method||'GET')!=='GET'){
   writes.push([p,init.body]);
   if(p.includes('generation-')||p.endsWith('/asset-generations')||p.startsWith('/api/jobs'))throw Error('不得提交生成');
 }
 if(p===window.stall){
   window.pendingSignal=init.signal;
   await new Promise(done=>window.releaseBatch=done);
 }
 if(p===window.offline)return new Response('{}',{status:503});
 return upstream(input,init);
};
"""
)


def seed(token, tide):
    import jobfiles
    from repositories.content import assets, variants
    from repositories.jobs import jobs

    pid = library.seed(token, tide)
    root = bc.mc.TMP / "files" / "5"

    def source(i):
        if tide:
            return tide / "CK2海岸六镜121104" / (library.desk.STILLS[i] + ".png")
        return bc.mc.TMP / "files" / "1" / f"seed-{i}.png"

    (root / "front.png").write_bytes(source(3).read_bytes())
    assets.replace_image_slot(5, "5/front.png", "封面定妆")
    variants.create(asset_id=5, variant_type="outfit", name="月下礼服")
    jid = jobs.create(
        {
            "project_id": pid,
            "capability": "image",
            "kind": "image",
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "海岸定妆",
            "prompt_snapshot": "海风吹起衣袖，临海行装",
            "input_refs": ["op:asset_image", "asset:5", "variant:1"],
        }
    )["id"]
    _, outputs = jobfiles.ensure_dirs(jid)
    paths = []
    for i in (1, 4, 3, 0):
        dest = outputs / f"look-{i}.png"
        dest.write_bytes(source(i).read_bytes())
        paths.append(jobfiles.relative(dest))
    assert jobs.claim_next("check", 60)["id"] == jid == 4
    jobs.set_running(jid, "check")
    jobs.succeed(jid, "check", "", paths, 10)
    return pid


def exercise(frontend=None, shots=None, tide=None, before=False):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token, tide)
        js = c.eval

        def test(name, expr, timeout=6):
            if not bc.wait_for(c, expr, timeout=timeout):
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,q('#view-root').innerText.slice(0,460),q('dialog[open]')?.innerText.slice(0,150)]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(sel):
            js(f"q({json.dumps(sel)}).click()")

        def pick(sel, value):
            js(
                f"""(()=>{{const s=q({json.dumps(sel)});s.value={json.dumps(str(value))};s.dispatchEvent(new Event('change',{{bubbles:true}}))}})()"""
            )

        def snap(name):
            bc.capture(
                c, shots, ("改前" if before else "改后") + "-" + str(name), delay=180
            )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#assets/0")
        test("从资产库交接", "!!q('[data-studio=\\\"5\\\"]')", 12)
        click('[data-studio="5"]')
        test(
            "目标角色与四张候选",
            "q('#as-target')?.value==='5' && qa('[data-candidate-tick]').length===4",
            12,
        )
        snap("入口")
        if not before:
            test(
                "交接直达定妆",
                "q('[data-as-tab=looks]')?.getAttribute('aria-selected')==='true'",
            )
            click("[data-as-tab=looks]")
            test(
                "定妆板",
                'visible(q("[data-look-wall]")) && !!q("[data-look-main] img")?.naturalWidth',
            )
            snap("定妆")
        click("[data-as-tab=image]")
        test("生成设置", "visible(q('#as-img-prompt'))")
        if not before:
            click("[data-as-tab=picks]")
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            lib.size(c, w, h, theme)
            js("window.scrollTo(0,0)")
            top, spill = js(
                "[Math.round(q('.as-cand-media img').getBoundingClientRect().top),document.documentElement.scrollWidth-document.documentElement.clientWidth]"
            )
            print(w, top, spill, flush=True)
            if not before:
                assert spill <= 1, (w, spill)
            snap(w)
        if not before:
            click("[data-as-tab=looks]")
            test(
                "小屏切换可见主图",
                "q('[data-look-main] img').getBoundingClientRect().bottom<=innerHeight && q('[data-as-tab=looks]').getBoundingClientRect().top>=0",
            )
            snap("小屏定妆")
            click("[data-as-tab=picks]")
            test(
                "小屏切换看到候选",
                "q('.as-cand-media img').getBoundingClientRect().top<innerHeight-64",
            )
            snap("小屏挑选")
        lib.size(c, 1440, 900)
        js("q('#as-cands').scrollIntoView({block:'start'})")
        test("实际候选图", "qa('.as-cand-media img').every(i=>i.naturalWidth>0)")
        snap("候选")
        if before:
            js("window.stall='/api/jobs/2/artifacts'")
            pick("[data-candidate-history]", 2)
            test(
                "旧版慢切换仍可操作",
                "typeof window.releaseBatch==='function' && !q('[data-confirm-img]').disabled && q('[data-candidate-history]').value==='2' && q('[data-compare-job]').dataset.compareJob==='4'",
            )
            js("releaseBatch()")
            return

        def tick(i):
            click(f'[data-candidate-tick="{i}"]')

        def tab(key):
            click(f"[data-as-tab={key}]")

        def group(value):
            pick("[data-look-group]", value)

        tab("looks")
        test(
            "优先正面定妆",
            "q('[data-look-main] img').src.endsWith('front.png') && q('[data-look-wall]').innerText.includes('2 / 4')",
        )
        group(1)
        test(
            "看图不改生成目标",
            "q('#as-img-variant')?.value==='0' && q('[data-look-main] img')?.naturalWidth>0",
        )
        js("window.formReference=q('[data-look-main] img').src")
        snap("服饰")
        group(2)
        test(
            "空服饰不借用基础图",
            "!q('[data-look-main]') && q('[data-look-plan]').innerText.includes('配置')",
        )
        group(0)
        click("[data-look-qa]")
        test(
            "质检仅当前角色",
            """q('#qa-summary') && qa('[data-qa-open]').map(e=>e.dataset.qaOpen).join()==='5'""",
        )
        snap("质检")
        click("#qa-close")
        tab("picks")
        tick(0)
        tick(1)
        click("[data-candidate-pair]")
        test(
            "两张候选原图对照",
            """qa('.cc-film img').length===2 && qa('.cc-film img').every((e,i)=>e.src.endsWith('/4/artifacts/'+i)&&e.naturalWidth)""",
        )
        snap("两张对照")
        click(".cc [data-swap]")
        click(".cc [data-wipe]")
        test(
            "交换后滑动对照",
            "q('.cc-film.wipe img')?.src.endsWith('artifacts/1') && !q('.cc-adjust').hidden",
        )
        click(".cc [data-close]")
        test("关闭对照", "!q('dialog.cc')")
        click('[data-compare-candidate="1"]')
        test(
            "优先原形态参考图",
            "q('.cc-film img')?.src===formReference && qa('.cc-film img')[1]?.src.endsWith('4/artifacts/1')",
        )
        snap("参考对照")
        click(".cc [data-close]")
        test("关闭原图", "!q('dialog.cc')")
        pick('[data-save-target="0"]', "base")
        pick("[data-candidate-target]", 1)
        click('#as-cands [data-studio-job="4"]')
        test(
            "精确打开来源作业",
            "visible(q('[data-back-studio]')) && q('#gen-drawer')?.innerText.includes('#4')",
        )
        snap("来源作业")
        click("[data-back-studio]")
        test(
            "返回挑选保留两张及目标",
            "visible(q('[data-candidate-pair]')) && qa('[data-candidate-tick]:checked').length===2 && q('[data-candidate-target]').value==='1'",
        )

        def history(i):
            pick("[data-candidate-history]", i)

        js("window.stall='/api/jobs/2/artifacts'")
        history(2)
        test(
            "慢切换锁定旧批次",
            "typeof window.releaseBatch==='function' && q('[data-confirm-img]').disabled && q('[data-candidate-tick]').disabled && q('[data-candidate-import]').disabled && !q('[data-candidate-history]').disabled",
        )
        history(3)
        test(
            "只采纳最后一次选择",
            "q('[data-compare-job]')?.dataset.compareJob==='3' && window.pendingSignal?.aborted && !!q('[data-candidate-tick]')",
        )
        js("window.stall=null;window.offline='/api/jobs/2/artifacts';releaseBatch()")
        history(2)
        test(
            "失败回退保留一致批次",
            "q('[data-candidate-status]')?.innerText.includes('失败') && q('[data-compare-job]').dataset.compareJob==='3' && q('[data-candidate-history]').value==='3'",
        )
        js("window.offline=null")
        history(4)
        test(
            "切回保留原批次选择",
            """qa('[data-candidate-tick]:checked').length===2 && q('[data-save-target]').value==='base' && q('[data-candidate-target]').value==='1'""",
        )
        click("[data-candidate-mark=favorite]")
        test(
            "收藏两张",
            "qa('.as-cand.is-favorite').length===2 && !q('[data-candidate-tick]:checked')",
        )
        pick("[data-candidate-filter]", "favorite")
        test("只看收藏", "qa('[data-cand-card]').length===2")
        tick(1)
        click("[data-candidate-mark=archived]")
        test(
            "淘汰后退出收藏",
            "qa('[data-cand-card]').length===1 && !q('[data-candidate-tick]:checked')",
        )
        pick("[data-candidate-filter]", "archived")
        test(
            "已淘汰不可存入",
            "qa('.as-cand.is-archived').length===1 && !q('[data-confirm-img]') && !q('[data-candidate-import]')",
        )
        tick(1)
        click("[data-candidate-mark=pending]")
        test("恢复待选", "!q('[data-cand-card]')")
        pick("[data-candidate-filter]", "active")
        test("未丢候选", "qa('[data-cand-card]').length===4")
        tick(0)
        tick(1)
        snap("批量挑选")
        lib.size(c, 390, 844, "night")
        js("q('[data-cand-card=\"2\"]').scrollIntoView({block:'center'})")
        test(
            "手机批量捷径可见",
            "(()=>{const b=qa('[data-batch-jump]')[2],r=b.getBoundingClientRect();return visible(b) && r.bottom<=innerHeight && b===document.elementFromPoint(r.left+r.width/2,r.top+r.height/2) && document.documentElement.scrollWidth<=document.documentElement.clientWidth})()",
        )
        snap("手机图卡")
        click('[data-batch-jump="2"]')
        test(
            "跳回批量操作",
            "q('[data-candidate-pair]').getBoundingClientRect().top>50 && q('[data-candidate-import]').getBoundingClientRect().bottom<=innerHeight",
        )
        snap("手机批量")
        lib.size(c, 1440, 900)
        path = "/api/assets/5/generated-images/batch"
        js(f"window.offline='{path}'")
        click("[data-candidate-import]")
        test(
            "网络失败不丢选择",
            "q('[data-candidate-status]')?.innerText.includes('保留选择') && qa('[data-candidate-tick]:checked').length===2 && !q('[data-candidate-import]').disabled",
        )
        js("window.stall=offline;window.offline=null;window.releaseBatch=null")
        click("[data-candidate-import]")
        click("[data-candidate-import]")
        test(
            "写入中防双击",
            "!!window.releaseBatch && q('[data-candidate-import]').disabled && q('[data-candidate-history]').disabled && writes.filter(a=>a[0]===stall).length===2",
        )
        js("window.stall=null;releaseBatch()")
        test(
            "两张存入指定形态",
            "q('[data-candidate-status]')?.innerText.includes('新增 2') && !q('[data-candidate-tick]:checked')",
        )
        tab("looks")
        group(1)
        test(
            "定妆同步新图",
            "q('[data-look-group]').selectedOptions[0].innerText.includes('3 图')",
        )
        form = bc.api("/api/assets/5/variants", token)
        assert len(next(v for v in form if v["id"] == 1)["ref_images"]) == 3, form
        tab("picks")
        pick('[data-save-target="2"]', "base")
        click('[data-confirm-img="2"]')
        test(
            "单图指定基础组",
            "q('[data-candidate-status]')?.innerText.includes('存入基础参考图')",
        )
        tab("looks")
        group(0)
        test(
            "封面保持原图",
            "q('[data-look-main] img')?.src.endsWith('front.png') && q('[data-look-group]').selectedOptions[0].innerText.includes('3 图')",
        )
        group(1)
        click("[data-look-edit]")
        test(
            "直达对应形态提示词",
            "document.activeElement===q('#as-vp-1') && !!q('#as-vp-1')",
        )
        js(
            "q('#as-vp-1').value='风衣下摆有银色绣纹';q('#as-vp-1').dispatchEvent(new Event('input',{bubbles:true}))"
        )
        click('[data-edit-variant="1"]')
        click('[data-edit-variant="1"]')
        test(
            "收起再开保留形态草稿",
            """q('#as-vp-1')?.value.includes('银色绣纹') && !!q('[data-variant-draft]:not([hidden])')""",
        )
        js("qa('.toast-x').forEach(b=>b.click());window.scrollTo(0,0)")
        snap("编辑形态")
        click('[data-save-variant="1"]')
        test(
            "形态单次保存",
            """writes.filter(a=>a[0]==='/api/asset-variants/1').length===1 && !q('[data-variant-draft]:not([hidden])')""",
        )
        click('[data-move-variant="1"][data-dir="1"]')
        test(
            "一次请求完成相邻交换",
            """q('.as-variant[data-variant]')?.dataset.variant==='2' && writes.filter(a=>a[0].startsWith('/api/asset-variants')).length===2""",
        )
        click('[data-show-form="1"]')
        test(
            "排序后按身份查看形态",
            "visible(q('[data-look-main]')) && q('[data-look-group]').value==='1' && q('[data-look-edit]').innerText.includes('银色绣纹')",
        )
        click("[data-look-use]")
        test(
            "显式选择生成目标",
            "visible(q('#as-img-variant')) && q('#as-img-variant').value==='1' && q('[data-compose-variant]') && !q('[data-compose-variant]').disabled",
        )
        tab("looks")
        group(1)
        click("[data-look-plan]")
        test(
            "补视角直达形态配置",
            "visible(q('[data-vv-submit]')) && qa('[data-vv-key]').length>=3 && document.body.innerText.includes('临海行装')",
        )
        js("qa('.toast-x').forEach(b=>b.click())")
        test(
            "补视角跳过已有图并展示真实底图",
            "qa('[data-vv-key]:checked').length===2 && q('dialog .gs-source img')?.src===formReference && q('dialog .gs-source img')?.naturalWidth>0",
        )
        snap("补视角")
        click("[data-vv-cancel]")
        test(
            "仅准备未提交",
            "!q('[data-vv-submit]') && !writes.some(a=>a[0].includes('generation')||a[0].startsWith('/api/jobs')) && !window.__errs.length",
        )
        from repositories.jobs import jobs

        assert not jobs.get(5)
        # 模拟离开后返回，服务端历史中仅有 operation 和 capability，没有提交时的前端 kind。
        js(r"""
          window.backlog=window.fetch;
          window.fetch=async(input,init={})=>{
            const p=new URL(input.url||input,location.href).pathname;
            const route='/api/projects/1/asset-generations';
            const text={job_id:41,operation:'character_profile',capability:'text',target_asset_id:5};
            if(p===route){
              const list=await (await backlog(input,init)).json();
              return Response.json([{...text,status:'running'},...list.map(j=>j.job_id===4?{...j,status:'running'}:j)]);
            }
            if (p===route+'/41') {
              if(!window.pollReady) await new Promise(r=>window.releaseText=r);
              return Response.json({...text,status:'succeeded',can_fill:true,fields:{summary:'回航时风停了'}});
            }
            return backlog(input,init);
          };
          location.hash='#assets/0';
        """)
        test("返回资产库复查后台任务", "!!q('[data-studio=\"5\"]')")
        click('[data-studio="5"]')
        test(
            "还原进行中的双轨任务",
            "q('#as-jobchip-text')?.innerText.includes('41') || q('#as-jobchip-text')?.textContent.includes('41')",
        )
        tab("picks")
        history(3)
        test(
            "等待新作业时审选历史批次",
            "q('[data-compare-job]')?.dataset.compareJob==='3' && !!q('[data-candidate-tick]')",
        )
        tick(0)
        js(
            "window.pollReady=true;window.releaseText?.();document.dispatchEvent(new Event('visibilitychange'))"
        )
        test(
            "恢复的文字作业回到回稿区",
            "q('#as-preview-slot textarea')?.value==='回航时风停了' && !q('[data-fill-preview]').disabled && !reads.some(p=>p.includes('/jobs/41/artifacts'))",
            10,
        )
        test(
            "新作业完成保留正在审选的历史图",
            "q('[data-candidate-history]')?.value==='3' && q('[data-candidate-tick]')?.checked && q('[data-candidate-history] option[value=\"4\"]') && q('#as-notice').textContent.includes('已完成') && !window.__errs.length",
        )
        assert not jobs.get(5)


MUTATIONS = [
    (
        "js/views/asset-studio.js",
        "if (j === d.textJob) d.preview = next;",
        "if (j.kind === 'text') d.preview = next;",
        "恢复的文字作业回到回稿区",
    ),
    ("js/views/assets.js", "tab:'looks'", "tab:'text'", "交接直达定妆"),
    (
        "js/views/asset-looks.js",
        "|| images.find(i => i.key === primary)",
        "|| images[0]",
        "优先正面定妆",
    ),
    (
        "js/views/asset-picks.js",
        "const preferred = d.candidates.variant_id || 0;",
        "const preferred = 0;",
        "优先原形态参考图",
    ),
    (
        "js/views/asset-picks.js",
        "const locked = !!pending || review.busy;",
        "const locked = review.busy;",
        "慢切换锁定旧批次",
    ),
    (
        "js/views/asset-picks.js",
        "pending?.abort();\n    const reader",
        "void pending;\n    const reader",
        "只采纳最后一次选择",
    ),
]
if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("before", "tide", "screenshots"):
        p.add_argument("--" + flag, type=Path)
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--case", type=int)
    args = p.parse_args()
    if args.case is not None:
        path, old, new, label = MUTATIONS[args.case]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                exercise(copy)
            except AssertionError as failure:
                if not failure.args or failure.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("未拦截 " + label)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, args.screenshots, args.tide, bool(args.before))
