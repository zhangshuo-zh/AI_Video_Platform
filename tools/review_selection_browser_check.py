"""长片审核队列。在临时库中审核真实本地文件，禁止外部推理。"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import production_browser_check as bc

RECORD = (
    bc.FORM_RECORDER
    + r"""
window.reads=0;window.details=0;window.writes=[];window.backlog=0;
window.player=()=>q('#job-review-detail [data-issue-screen] video');
window.checked=()=>qa('[data-pick]:checked').map(x=>Number(x.dataset.pick)).sort((a,b)=>b-a);
const originalFetch=window.fetch.bind(window);
window.fetch=async(input,opts={})=>{
  const path=new URL(input.url||input,location.href).pathname;
  if((opts.method||'GET')!=='GET') {
    if (path!=='/api/jobs/review-batch') throw Error('非预期请求 '+path);
    writes.push(JSON.parse(opts.body));
  }
  if(path.endsWith('/review')) details++;
  if(!path.endsWith('/job-reviews'))return originalFetch(input,opts);
  reads++;backlog++;
  try{
    if(window.simulate==='offline')return Response.json({detail:'暂不可用'},{status:503});
    if(window.simulate==='pending')await new Promise(resolve=>window.release=resolve);
    const result=await originalFetch(input,opts);
    if(window.simulate==='returned'){
      const rows=await result.json();
      rows[0].signatures.push({decision:'returned',anchor:'artifact',note:'另一位审核员已退回'});
      rows[0].counts.returned=1;
      window.simulate=null;
      return Response.json(rows);
    }
    if(window.simulate==='changed'){
      const rows=await result.json();
      rows[0].base_version='changed';
      window.simulate=null;
      return Response.json(rows);
    }
    return result;
  }finally{backlog--}
};
window.ready=()=>player()?.readyState>=2 && !!q('#job-review-detail [data-check]') &&
    !q('[data-rq-verifying]') && !backlog;
window.hit=sel=>{
  const element=q(sel);
  element.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
  const r=element.getBoundingClientRect();
  if(!visible(element)||!element.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))throw Error('控件被遮挡 '+sel);
  element.click();
};
window.until=async f=>{
  const end=performance.now()+14000;
  while(!f()){
    if(performance.now()>end)return false;
    await new Promise(r=>setTimeout(r,8));
  }
  return true;
};
"""
)


def seed(token, count, media):
    import jobfiles
    from repositories.content import episodes, shots
    from repositories.jobs import jobs

    uid = bc.mc._admin_id()
    pid = bc.api("/api/projects", token, "POST", {"name": "长镜头审核"})["id"]
    eid = episodes.create(pid, "本集 · 雨夜")["id"]
    if media:
        clips = [media / f"{i:02}.mp4" for i in range(1, 11)]
    else:
        clip = bc.mc.TMP / "sample.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=teal:s=320x176:d=2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ],
            check=True,
        )
        clips = [clip]
    digest = hashlib.sha256()
    for i in range(count):
        sid = shots.create(eid, f"画面-{i + 1}", "雨夜码头", 4, [])["id"]
        jid = jobs.create(
            {
                "project_id": pid,
                "episode_id": eid,
                "shot_id": sid,
                "capability": "video",
                "kind": "video_local",
                "execution_mode": "local",
                "provider_code": "mock",
                "model_code": "mock-1",
                "adapter_version": "mock",
                "prompt_snapshot": "雨夜码头",
                "params": {},
                "input_refs": [],
                "created_by": uid,
            }
        )["id"]
        assert jobs.claim_next("select", 60)["id"] == jid == i + 1
        _, folder = jobfiles.ensure_dirs(jid)
        path = folder / f"{jid}.mp4"
        shutil.copyfile(clips[i % len(clips)], path)
        digest.update(path.read_bytes())
        jobs.succeed(jid, "select", "", [jobfiles.relative(path)], 10)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return digest.hexdigest()


def check(c, condition, name):
    if c.eval("until(()=>Boolean(" + condition + "))") is not True:
        print(
            c.eval(
                "[location.hash,reads,details,checked(),__errs,player()?.readyState,q('#view-root')?.innerText.slice(0,350)]"
            )
        )
        raise AssertionError(name)


def exercise(args, frontend):
    old = bool(args.before)
    count = args.count
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1" if args.desk else "0",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        digest = seed(token, count, args.media)
        js = c.eval
        bc.viewport(c, 1440, 960)
        c.cmd("Page.navigate", url=bc.BASE + f"/#review/1/a{count}")
        assert bc.wait_for(c, "window.ready && ready()", 14), js(
            "[location.hash,__errs,q('#view-root')?.innerText.slice(-300)]"
        )
        assert js("!!q('.rv-desk')") == args.desk
        if not args.desk and (not old or count <= 96):
            check(
                c,
                f"qa('.finish-identity strong').length==={count} && q('.finish-identity strong').textContent==='画面-{count}'",
                "长表分镜摘要",
            )
        js("window.original=player();original.pause();original.currentTime=.36")
        check(
            c,
            "!original.seeking && Math.abs(original.currentTime-.36)<.04",
            "先定位播放头",
        )

        def picture(suffix):
            if args.pictures:
                js(
                    "q('.rq-filters').scrollIntoView({block:'center',behavior:'instant'})"
                )
                label = (
                    ("旧版" if old else "新版")
                    + str(count)
                    + ("桌面" if args.desk else "长表")
                )
                bc.capture(c, args.pictures, label + suffix)

        picture("-待选")
        js("reads=details=0;window.start=performance.now()")
        actions = 0
        index = 0
        while index < 50:
            if index == 40 and args.desk:
                js("hit('[data-rv-next]')")
                check(c, f'''!!q('[data-pick="{count - 40}"]')''', "第二页")
                actions += 1
            if old:
                js(f'''window.prior=player();hit('[data-pick="{count - index}"]')''')
                index += 1
            else:
                assert js("visible(q('[data-rq-mark]'))"), "仅本页未签作业可选"
                js("hit('[data-rq-mark]')")
                index = 40 if args.desk and not index else 50
            actions += 1
            check(
                c,
                f"ready() && checked().length==={index} && q('.review-batch-actions .chip')?.textContent==='已选 {index} 条' && (!window.prior || !prior.isConnected)",
                "版本核验后才可签字",
            )
            assert js("checked()") == list(range(count, count - index, -1)), (
                "勾选范围准确"
            )
        result = js("""({ms:Math.round(performance.now()-start),queue:reads,details,retained:original===player(),
                        current:player().currentTime, summaries:qa('.finish-identity strong').length})""")
        result.update(
            count=count, desktop=args.desk, before=old, actions=actions, digest=digest
        )
        if old:
            assert result["queue"] == result["details"] == 50, result
        else:
            assert result["retained"] and abs(result["current"] - 0.36) < 0.04, (
                "不重挂播放器"
            )
            assert (
                result["queue"] == (2 if args.desk else 1) and result["details"] == 0
            ), "逐批一次读取"
        picture("")
        if count > 50:
            js(f'''window.prior=player();hit('[data-pick="{count - 50}"]')''')
            if old:
                check(
                    c,
                    "ready() && !prior.isConnected && checked().length===51",
                    "旧版可超过上限",
                )
            else:
                assert js(
                    "checked().length===50 && q('[data-rq-mark]').disabled && !backlog && q('[data-rq-room]').textContent.includes('剩余 0 / 50')"
                ), "第五十一项拦截"
                assert js(
                    "visible(q('[data-rq-feedback]')) && q('[data-rq-feedback]').textContent.includes('每批最多 50 条')"
                ), "就地解释上限"
            result["after_51"] = js("checked().length")
            picture("-尝试第51项")
        assert not js("writes.length || __errs.length")
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if not old and not args.time_only:
            try:
                verify(c, count)
            except Exception:
                print(
                    js("""(()=>{
                  const b=q('[data-batch=approved]'),r=b?.getBoundingClientRect();
                  const over=r && document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
                  return [r?.toJSON(),over?.tagName,over?.className,over?.id,
                    q('.selection-toggle')?.getBoundingClientRect().toJSON(),scrollY,checked(),__errs];
                })()""")
                )
                if args.pictures:
                    bc.capture(c, args.pictures, "异常现场", 0)
                raise


def verify(c, count):
    js = c.eval

    def search(text):
        js(f"""q('[data-rv-search]').value={json.dumps(text)};
            q('[data-rv-search]').dispatchEvent(new Event('input'))""")

    # 最末一条重新增选时，另一窗口退回先前已选的首条。文件版本没有变化。
    js(f"""hit('[data-pick="{count - 49}"]');
        q('#batch-review-note').value='整批待核';q('#batch-review-note').dispatchEvent(new Event('input'));
        window.simulate='returned';hit('[data-rq-mark]')""")
    check(
        c, "ready() && (!original.isConnected || checked().length===50)", "跨页签字核验"
    )
    assert js("checked()") == list(range(count - 1, count - 50, -1)), "同版退回移出本批"
    assert js("""!q('#batch-review-note').value && !writes.length &&
      q('.bar.warn')?.textContent.includes('重新核对')"""), "不沿用上批意见"
    js("window.original=player();hit('[data-batch=clear]')")
    assert js("!checked().length && !q('[data-batch]') && player()===original"), (
        "清空不打断播放"
    )
    search("#1")
    js("window.simulate='offline';hit('[data-rq-mark]')")
    check(c, "ready()", "核验失败后解锁")
    assert js("!checked().length && !q('[data-batch]')"), "失败不沿用待选范围"
    assert js(
        "visible(q('[data-rq-feedback]')) && q('[data-rq-feedback]').textContent.includes('本次未增选')"
    ), "就地解释读取失败"
    js("window.simulate='pending';hit('[data-rq-mark]')")
    check(c, 'window.release && q("[data-rq-verifying]")', "等待服务器")
    js("window.previousReads=reads;q('[data-rq-mark]').click()")
    assert js("reads===previousReads && !checked().length && !q('[data-batch]')"), (
        "未核验不签字且互斥"
    )
    js("window.simulate='';window.release()")
    check(c, "ready() && checked().length===1", "精确筛选")
    assert js("q('[data-rq-feedback]').hidden && !q('.toast-item')"), (
        "连续警告不遮挡批签"
    )
    assert js("String(checked())==='1' && !writes.length"), "只勾选筛选中的作业"
    search("#" + str(count))
    assert js("q('[data-rq-scope]').innerText.includes('#1')"), "筛选外保留"
    js("""q('#batch-review-note').value='仅限本版';q('#batch-review-note').dispatchEvent(new Event('input'));
        window.simulate='changed';hit('[data-rq-mark]')""")
    check(c, "ready() && (!original.isConnected || checked().length===2)", "换版识别")
    assert js(
        "String(checked())==='1' && !q('#batch-review-note').value && q('.bar.warn')?.innerText.includes('重新核对')"
    ), "版本变化取消且清备注"
    js("hit('[data-rq-mark]')")
    check(c, "ready() && checked().length===2", "重新核对才可增选")
    expected = js(
        """qa('[data-pick]:checked').map(b=>({job_id:+b.dataset.pick,base_version:b.dataset.version,pending_only:true})).sort((a,b)=>b.job_id-a.job_id)"""
    )
    js("hit('[data-batch=approved]')")
    check(
        c,
        "ready() && q('.selection-receipt summary') && !q('[data-batch]')",
        "等同版回执",
    )
    assert js("writes") == [{"items": expected, "decision": "approved", "note": ""}]
    assert js(
        "qa('.selection-receipt li').length===2 && qa('.selection-receipt li').every(x=>x.textContent.includes('还差'))"
    ), "未核对清单逐条拒绝"
    js("""(async()=>{const {store}=await import('/js/store.js');
        window.release=null;window.simulate='pending';hit('[data-rq-mark]');
        store.permissions=store.permissions.filter(p=>p!=='review:sign')})()""")
    check(c, "!!window.release", "撤权在途")
    js("window.simulate='';release()")
    check(c, "ready()", "撤权解锁")
    assert js(
        "!q('[data-batch]') && !checked().length && writes.length===1 && !__errs.length"
    ), "撤权不恢复勾选"
    print("通过 · 未核验不允许批签，筛选外保留、版本变化、清单未完成、互斥和撤权保护")


MUTATIONS = {
    "limit": ("if (next.size>REVIEW_BATCH_LIMIT)", "if (false)", "第五十一项拦截"),
    "fresh": (
        "item.version !== q.base_version",
        "false",
        "版本变化取消且清备注",
    ),
    "returned": (
        "item.pendingOnly && !batchCandidate(q)",
        "false",
        "同版退回移出本批",
    ),
    "permission": (
        "if (!maySign() || !slot.isConnected",
        "if (!current() || !slot.isConnected",
        "撤权不恢复勾选",
    ),
    "clear": (
        "if (!picked.size) batchBar.remove();",
        "if (!picked.size) return;",
        "清空不打断播放",
    ),
}

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--before", type=Path)
    p.add_argument("--media", type=Path)
    p.add_argument("--pictures", type=Path)
    p.add_argument("--count", choices=[50, 51, 100], type=int, default=51)
    p.add_argument("--desk", action="store_true")
    p.add_argument("--time-only", action="store_true")
    p.add_argument("--mutation", choices=MUTATIONS)
    args = p.parse_args()
    if not __debug__:
        p.error("必须开启断言")
    if args.mutation:
        if args.time_only or args.before or args.count < 51:
            p.error("反验使用新版完整流程和大于 50 条的队列")
        source, change, target = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/views/review.js", source, change) as front:
            try:
                exercise(args, front)
            except AssertionError as e:
                if str(e) != target:
                    raise
                print("精确拦截", target)
            else:
                raise AssertionError("漏拦截 " + target)
    else:
        exercise(args, args.before.resolve() if args.before else None)
