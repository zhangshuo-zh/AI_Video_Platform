"""同镜选片墙，使用本机存档样片或测试色片，隔离库，无 Worker。"""

import argparse
import json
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
window.writes=[];
window.clips=()=>qa('.r4-grid video');
window.ready=()=>clips().length>0 && clips().every(v=>v.readyState>=2 && !v.seeking && !v.error);
window.set=(selector,value,event='change')=>{
  const el=q(selector);el.value=value;el.dispatchEvent(new Event(event,{bubbles:true}));
};
window.failWall=false;
window.currentMovie=()=>q('[data-issue-screen] video');
window.pickFile=()=>q('[data-review-file]')?.value;
window.badVersion=false;
window.delayed=false;
window.calls=0;
const originalFetch=fetch;
window.fetch=async(input,opts={})=>{
 const p=new URL(input.url || input,location.href).pathname;
 if ((opts.method||input.method||'GET')!=='GET' && p.startsWith('/api/jobs')) {
   writes.push(p);throw Error('禁止写入作业或审核');
 }
 if(p==='/api/shots/1/workbench') {
   calls++;
   if(failWall) return new Response('{}',{status:503});
   if(delayed) await new Promise(resolve=>window.releaseWall=resolve);
   if(badVersion) {
     const response=await originalFetch(input,opts);
     const data=await response.json();
     data.videos.jobs.find(j=>j.job_id===4).artifact_version='changed';
     return Response.json(data);
   }
 }
 return originalFetch(input,opts);
};
"""
)


def seed(token, sample):
    import jobfiles
    import services
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    def post(url, **data):
        return bc.api(url, token, "POST", data)["id"]

    pid = post("/api/projects", name="海上来信")
    eid = post("/api/projects/1/episodes", title="潮汐异动")
    sid = post("/api/episodes/1/shots", summary="岑听澜回眸，海岸余晖", duration=2)
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    uid = bc.mc._admin_id()
    movie = Path("deliverables/岑听澜/CK2回眸视频121104/tide-v4.mp4")

    def add(name, sources, parent=None):
        jid = jobs.create(
            dict(
                project_id=pid,
                episode_id=eid,
                shot_id=sid,
                capability="video",
                kind="video_local",
                execution_mode="local",
                provider_code="mock",
                model_code=name,
                adapter_version="mock",
                prompt_snapshot="回眸",
                params={"fps": 24, "seed": 121104, "steps": 20, "width": 960, "height": 528},
                input_refs=[],
                created_by=uid,
                rework_of_job_id=parent,
            )
        )["id"]
        assert jobs.claim_next("wall-test", 60)["id"] == jid
        _, folder = jobfiles.ensure_dirs(jid)
        refs = []
        for source in sources:
            if source is None:
                output = folder / "说明.txt"
                output.write_text("本件不是视频。")
            else:
                output = folder / f"片段{source}.mp4"
                src = (
                    ("-ss", str(cinema.CUTS[source] / 24), "-i", movie)
                    if sample and movie.is_file()
                    else (
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c={['red', 'blue', 'teal', 'orange', 'green', 'purple'][source]}:s=480x264",
                    )
                )
                cinema.ff(
                    *src,
                    "-t",
                    1.4 + source * 0.1,
                    "-an",
                    "-c:v",
                    "libx264",
                    "-vf",
                    "scale=960:528",
                    "-r",
                    24,
                    "-pix_fmt",
                    "yuv420p",
                    output,
                )
            refs.append(jobfiles.relative(output))
        jobs.succeed(jid, "wall-test", "", refs, 10)
        return jid

    base = add("原片", [0])
    reviews.upsert_sign(
        project_id=pid,
        target_kind=reviews.JOB,
        target_id=base,
        gate_id=None,
        base_version=services.artifact_version(jobs.get(base)),
        anchor="artifact",
        decision="approved",
        note="测试",
        user_id=uid,
    )
    add("动势版", [4])
    add("余晖版", [1])
    add("回眸复核", [None, 3, 5], base)
    return sid


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        sid = seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,110),
                  clips().map(v=>[v.src,v.readyState,v.seeking,v.error?.code]),q('[data-view]')?.tagName,
                  document.querySelector('dialog[open]')?.innerText.slice(0,400), q('#view-root')?.innerText.slice(-480)]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(sel):
            assert js(f"visible(q({json.dumps(sel)}))"), sel
            js(f"q({json.dumps(sel)}).click()")

        def snap(key):
            bc.capture(c, shots, "选片-" + ("改前-" if old else "改后-") + str(key), delay=280)

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + f"/#shot/0/a{sid}")
        test("选片墙入口", "window.q && visible(q('[data-wall]'))")
        click("[data-wall]")
        test("四路解码", "clips().length===4 && ready()")
        for w, h, mode in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
            (640, 360, "night"),
        ]:
            lib.size(c, w, h, mode)
            js("q('.r4-wall').scrollTop=0")
            snap(w)
            dimensions = js("""(()=>{const wall=q('.r4-wall'),r=wall.getBoundingClientRect();
              return [innerWidth,wall.scrollHeight-wall.clientHeight,wall.scrollWidth-wall.clientWidth,
              clips().filter(v=>{const b=v.getBoundingClientRect();return b.top>=r.top && b.bottom<=Math.min(r.bottom,q('.r4-transport').getBoundingClientRect().top)}).length]})()""")
            print("宽度、纵向剩余、横向剩余、可见画面", dimensions)
            if not old:
                test(
                    "视口边界" + str(w),
                    "qa('.r4-wall,.r4-grid article,.r4-transport').every(el=>el.scrollWidth<=el.clientWidth+1) && document.documentElement.scrollWidth<=innerWidth",
                )
                if w not in (320, 640):
                    assert dimensions[1:] == [0, 0, 4], dimensions
                missed = js("""qa('.r4-wall button,.r4-wall select,.r4-wall input').filter(visible).filter(el=>{
                  el.scrollIntoView({block:'center',behavior:'instant'});
                  const r=el.getBoundingClientRect();
                  return !el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                }).map(el=>el.outerHTML.slice(0,110))""")
                assert not missed, (w, missed)
                print("可操作控件中心命中", w)
                if w >= 820:
                    click(".r4-wall [data-meta]")
                    test(
                        "展开参数仍完整显示四窗和操作" + str(w),
                        "q('.r4-wall').scrollHeight===q('.r4-wall').clientHeight && qa('.r4-wall .rw-meta').filter(visible).length===4",
                    )
                    click(".r4-wall [data-meta]")
        if old:
            return
        checks(c, test, click, snap)


def checks(c, test, click, snap):
    js = c.eval
    lib.size(c, 390, 844, "night")

    def tap(sel):
        lib.tap(c, ".r4-wall " + sel)

    tap("[data-meta]")
    test(
        "参数和计量可触达", "visible(q('.rw-meta')) && /种子 121104/.test(q('.rw-meta').innerText)"
    )
    tap("[data-meta]")
    tap("article:nth-child(2) [data-zoom]")
    test(
        "触控放大 B 窗",
        "qa('.r4-grid article:not([hidden])').length===1 && q('.r4-grow video')===clips()[1]",
    )
    tap(".r4-grow [data-zoom]")
    test("触控还原四窗", "qa('.r4-grid article:not([hidden])').length===4")
    js("""window.initialClips=clips(); window.origins=initialClips.map(v=>v.src);
      for(let i=0;i<4;i++) set('.r4-grid article:nth-child('+(i+1)+') select','首选');""")
    test("私人首选统计", "q('[data-tally]').value.includes('首选 4')")
    tap("[data-blind]")
    test(
        "盲看不泄露原标记或文件",
        "ready() && !visible(q('.r4-grid [data-cut]')) && qa('.r4-info').every(el=>!el.innerText) && qa('.r4-grid select').every(el=>!el.value) && !q('.r4-grid [data-rank=首选]') && !q('[data-tally]').value.includes('首选')",
    )
    js("""const i=clips().findIndex(v=>origins.includes(v.src));
    window.marked=clips()[i].closest('article');
    const reason=marked.querySelectorAll('select')[1];
    reason.value='构图';reason.dispatchEvent(new Event('change',{bubbles:true}));""")
    test(
        "盲看只显示本轮操作",
        "!marked.querySelector('select').value && marked.querySelectorAll('select')[1].value==='构图'",
    )
    tap("[data-blind]")
    test(
        "盲看改原因保留原评级",
        "marked.querySelector('select').value==='首选' && marked.querySelectorAll('select')[1].value==='构图'",
        1,
    )
    js("set('.r4-wall [data-filter]','备选')")
    test(
        "无匹配引导换筛选",
        "visible(q('[data-clear]')) && !clips().length && q('.r4-wall [data-play]').disabled",
    )
    tap("[data-clear]")
    test("清空筛选恢复候选", "ready() && clips().length===4")
    lib.size(c, 1440, 900)
    # 让复核截图同时呈现三种真实标记及未定候选，按文件区分，不依赖随机顺序。
    js("""for(const [index,value] of ['首选','备选','淘汰',''].entries()){
       const row=clips().find(v=>v.src===origins[index])?.closest('article');
       if(!row)continue;
       for(const [i,val] of [value,['构图','动作','节奏',''][index]].entries()){
          const el=row.querySelectorAll('select')[i];
          el.value=val;el.dispatchEvent(new Event('change',{bubbles:true}));
       }
    }""")
    js("""window.unavailable=clips()[0];
      unavailable.src='data:video/mp4,bad'""")
    test("单窗解码失败可重试", "visible(q('[data-retry-video]')) && clips().every(v=>v.paused)")
    click("[data-retry-video]")
    test("重试不影响其他候选", "ready() && !visible(q('[data-retry-video]'))")
    click(".r4-wall > header button")
    test(
        "关闭后释放解码器",
        "!q('.r4-wall') && initialClips.every(v=>!v.isConnected && !v.hasAttribute('src'))",
    )
    bc.mc.go(c, bc.BASE + "/#review/1/a4")
    test("审核页展示同镜选片墙", "visible(q('[data-review-wall]')) && !!q('[data-review-file]')")
    js("set('[data-review-file]','2')")
    test(
        "选中原清单第三件",
        "pickFile()==='2' && currentMovie()?.src.endsWith('/jobs/4/artifacts/2') && currentMovie().readyState>=2",
    )
    js("window.failWall=true")
    click("[data-review-wall]")
    test(
        "读取失败留在原件可重试",
        "!q('.r4-wall') && q('[data-wall-status]').innerText.includes('重试') && currentMovie().src.endsWith('/jobs/4/artifacts/2')",
    )
    js("window.failWall=false;window.badVersion=true")
    click("[data-review-wall]")
    test(
        "清单变化拒绝打开候选",
        "!q('.r4-wall') && q('[data-wall-status]').innerText.includes('变化')",
        2,
    )
    js("window.badVersion=false;window.delayed=true;window.prevCalls=calls")
    click("[data-review-wall]")
    js("q('[data-review-wall]').click()")
    test(
        "连点只请求一次",
        "window.releaseWall && calls===prevCalls+1 && q('[data-review-wall]').disabled",
    )
    js("set('[data-review-file]','1')")
    test(
        "期间切换至第二件",
        "pickFile()==='1' && currentMovie()?.src.endsWith('/jobs/4/artifacts/1') && currentMovie().readyState>=2",
    )
    js("delayed=false;releaseWall();new Promise(resolve=>setTimeout(resolve,180))")
    test("迟到响应不能重开旧墙", "!q('.r4-wall') && pickFile()==='1'")
    js("set('[data-rv-fps]','25');currentMovie().currentTime=.48")
    test("精确停帧", "!currentMovie().seeking && Math.abs(currentMovie().currentTime-.48)<.01")
    click("[data-review-wall]")
    test(
        "当前件置于 A 窗且按比例对齐",
        "ready() && clips()[0].closest('article').hasAttribute('data-current') && clips()[0].src.endsWith('/jobs/4/artifacts/1') && Math.abs(clips()[0].currentTime-.48)<.01 && clips().every(v=>Math.abs(v.currentTime/v.duration-clips()[0].currentTime/clips()[0].duration)<.001)",
    )
    snap("审核联动")
    click(".r4-wall [data-meta]")
    test("标记后展开参数无滚动", "q('.r4-wall').scrollHeight===q('.r4-wall').clientHeight")
    snap("参数")
    click(".r4-wall [data-meta]")
    click('.r4-wall [data-frame="1"]')
    test(
        "按审核页所选帧率同步步进",
        "ready() && Math.floor(clips()[0].currentTime*25)===13 && q('.r4-wall [data-frame]').title.includes('25 fps') && clips().every(v=>Math.abs(v.currentTime/v.duration-clips()[0].currentTime/clips()[0].duration)<.0001)",
    )
    click(".r4-wall [data-next]")
    test(
        "真实签字展示通过",
        "ready() && clips().length===1 && clips()[0].src.endsWith('/jobs/1/artifacts/0') && q('.rw-state').innerText==='已通过'",
    )
    click(".r4-wall [data-prev]")
    test("同作业的两件各自独立", "ready() && clips()[1].src.endsWith('/jobs/4/artifacts/2')")
    js("set('.r4-wall [type=range]','360','input')")
    test("候选同步定位", "ready() && clips().every(v=>Math.abs(v.currentTime/v.duration-.36)<.001)")
    js("window.expectedTime=clips()[1].currentTime;window.opened=clips()")
    click(".r4-wall article:nth-child(2) [data-view]")
    test(
        "返回审核按原件号与时间定位",
        "!q('.r4-wall') && pickFile()==='2' && currentMovie()?.src.endsWith('/jobs/4/artifacts/2') && currentMovie().readyState>=2 && !currentMovie().seeking && Math.abs(currentMovie().currentTime-expectedTime)<.01 && opened.every(v=>!v.hasAttribute('src'))",
    )
    click("[data-review-wall]")
    test(
        "重开保留审核件与时间",
        "ready() && clips()[0].src.endsWith('/jobs/4/artifacts/2') && Math.abs(clips()[0].currentTime-expectedTime)<.01",
    )
    click(".r4-wall [data-cut]")
    test(
        "工作台对比打开原件",
        "visible(q('#sw-ab-modal')) && q('#sw-ab-vid-a').src.endsWith('/jobs/4/artifacts/2') && q('#sw-ab-vid-a').readyState>=2",
    )
    click("#sw-ab-close")
    click("#sw-back")
    test(
        "工作台返回审核仍是该件",
        "pickFile()==='2' && currentMovie()?.src.endsWith('/jobs/4/artifacts/2') && Math.abs(currentMovie().currentTime-expectedTime)<.01",
    )
    lib.size(c, 390, 844, "night")
    lib.tap(c, "[data-review-wall]")
    test(
        "触屏直接从审核进入第三件",
        "ready() && clips()[0].src.endsWith('/jobs/4/artifacts/2') && !!q('.r4-wall [data-current]')",
    )
    tap("[data-blind]")
    test(
        "触屏盲看隐藏当前标记",
        "ready() && !q('.r4-wall [data-current]') && qa('.r4-wall [data-view]').length === 4 && !qa('.r4-wall [data-view]').some(visible)",
    )
    tap(".r4-transport input")
    test(
        "触屏盲看点击滑轨同步定位",
        "ready() && clips().every(v=>Math.abs(v.currentTime/v.duration-.50)<.02)",
    )
    snap("触控盲看")
    tap("[data-blind]")
    js("window.chosen=clips()[0].src;window.timeAtChoice=clips()[0].currentTime")
    tap("[data-view]")
    test(
        "触屏揭晓后审核所选原件",
        "!q('.r4-wall') && currentMovie()?.src===chosen && currentMovie().readyState>=2 && Math.abs(currentMovie().currentTime-timeAtChoice)<.01",
    )
    test("私人选片不写作业或审核", "!writes.length && !(window.__errs||[]).length")


MUTATIONS = [
    (
        "js/studio/wall.js",
        "value[other] = mark.read()?.[other] || '';",
        "value[other] = '';",
        "盲看改原因保留原评级",
    ),
    ("js/review-wall.js", "c.version === target.base_version", "true", "清单变化拒绝打开候选"),
    (
        "js/review-wall.js",
        "artifactChoice:{...clip.choice, time:at}",
        "artifactChoice:{...clip.choice,index:1,time:at}",
        "返回审核按原件号与时间定位",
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
                if not e.args or not isinstance(e.args[0], tuple) or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots)
