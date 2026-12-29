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
    if(window.blockBatch)return Response.json({detail:'未经确认'},{status:409});
    if(['empty','duplicate','lost'].includes(window.simulate)){
      window.blockBatch=true; // 重发仍计数，但不允许第二笔落库。
      if(simulate==='empty')return new Response(null,{status:200});
      if(simulate==='duplicate'){
        const item={job_id:3,ok:true,decision:'rejected',signed:false,reason:''};
        return Response.json({total:2,signed:2,refused:0,decision:'rejected',results:[item,item]});
      }
      const response=await originalFetch(input,opts);
      window.lostStatus=response.status;
      response.text=async()=>{throw new TypeError('模拟批签回执中断')};
      return response;
    }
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
                verify(c, count, token)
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


def verify(c, count, token):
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
    expected_writes = verify_scope(c, count, token, search)
    search("#4")
    js("""(async()=>{const {store}=await import('/js/store.js');
        window.release=null;window.simulate='pending';hit('[data-rq-mark]');
        store.permissions=store.permissions.filter(p=>p!=='review:sign')})()""")
    check(c, "!!window.release", "撤权在途")
    js("window.simulate='';release()")
    check(c, "ready()", "撤权解锁")
    assert js("writes") == expected_writes and js(
        "!q('[data-batch]') && !checked().length && !__errs.length"
    ), "撤权不恢复勾选"
    print(
        "通过 · 批签范围核对、版本变化、清单未完成、互斥、切集与撤权保护、空回执、重复项及回执中断不重发"
    )


def verify_scope(c, count, token, search):
    import jobfiles

    js = c.eval
    pid = bc.api("/api/context", token)["project_id"]
    queue = f"/api/projects/{pid}/job-reviews"
    rows = bc.api(queue, token)
    writes = []

    def pending_items(ids):
        return [
            {
                "job_id": r["job_id"],
                "base_version": r["base_version"],
                "pending_only": True,
            }
            for r in rows
            if r["job_id"] in ids
        ]

    ids = [count, 1]
    items = pending_items(ids)
    assert [i["job_id"] for i in items] == js("checked()") == ids
    js("""window.blockBatch=true;
        window.scope=()=>q('dialog[data-batch-scope][open]');
        window.note=text=>{const field=q('#batch-review-note');field.value=text;
          field.dispatchEvent(new Event('input'))};
        note('原范围意见')""")

    def open_scope(action, matched):
        js(f"hit('[data-batch={action}]')")
        assert js(
            "visible(scope()) && qa('dialog[data-batch-scope][open]').length===1"
        ), "筛选外签字须先确认"
        assert js("writes") == writes, "确认前禁止批签"
        assert "长镜头审核" in js("scope().innerText")
        assert ("通过" if action == "approved" else "驳回") in js("scope().innerText")
        assert js("qa('[data-scope-job]').length") == 2
        for item in items:
            jid = item["job_id"]
            group = "matched" if jid == matched else "outside"
            selector = f'[data-scope-group="{group}"] [data-scope-job="{jid}"]'
            text = js(f"q('{selector}')?.innerText")
            labels = (f"#{jid}", "第 1 集", f"第 {jid} 镜", item["base_version"][:6])
            assert text and all(part in text for part in labels), (
                "核对每组原作业和勾选版本",
                selector,
                text,
            )

    def unchanged(reason):
        check(c, "!scope()", reason)
        assert js("checked()") == ids and js(
            "q('#batch-review-note').value==='原范围意见' && !writes.length"
        ), reason

    def receipt(decision, note, reason):
        check(
            c,
            "ready() && q('.selection-receipt summary') && !q('[data-batch]')",
            reason,
        )
        writes.append({"items": items, "decision": decision, "note": note})
        assert js("writes") == writes, reason

    search("#999")
    open_scope("rejected", None)
    assert js("q('[data-scope-only]').disabled"), "零匹配不能只留匹配项"
    for event in ("keyDown", "keyUp"):
        c.cmd(
            "Input.dispatchKeyEvent",
            type=event,
            key="Escape",
            code="Escape",
            windowsVirtualKeyCode=27,
        )
    unchanged("Esc 关闭核对")
    search("#1")
    open_scope("approved", 1)
    js("hit('[data-scope-cancel]')")
    unchanged("取消核对")

    # 模拟顶栏已切到下一集但写回仍悬挂。旧页尚未卸载，contextGeneration 尚未变化。
    open_scope("approved", 1)
    assert js("""(async()=>{
        const {store}=await import('/js/store.js'),{api}=await import('/js/api.js');
        const save=api.setContext, old=store.currentEpisodeId, generation=store.contextGeneration;
        api.setContext=()=>new Promise((_,reject)=>window.rollbackEpisode=async()=>{
          api.setContext=save;reject(Error('模拟切集失败'));await store.pendingEpisodeWrite;
          return !store.pendingEpisodeWrite && store.currentEpisodeId===old;
        });
        store.commitEpisode(old+1,{optimistic:true});
        await Promise.resolve();
        return !!store.pendingEpisodeWrite && store.currentEpisodeId===old+1 &&
          generation===store.contextGeneration && !!window.rollbackEpisode;
    })()"""), "乐观切集在途"
    js("hit('[data-scope-sign]')")
    unchanged("乐观切集在途不能确认旧批签")
    js("hit('[data-batch=rejected]')")
    assert js("!scope() && !writes.length"), "乐观切集在途不能打开旧批签"
    assert js("rollbackEpisode()"), "模拟切集回退"

    # 模拟弹窗打开时队列的匹配集发生变化，旧确认不能继续签字。
    open_scope("approved", 1)
    search(f"#{count}")
    js("q('[data-scope-sign]')?.click()")
    unchanged("核对范围变动后不提交旧确认")
    open_scope("rejected", count)
    js("hit('[data-scope-only]')")
    check(c, "!scope()", "缩小范围后关闭核对")
    assert (
        js("checked()") == [count]
        and js("""!writes.length && !q('#batch-review-note').value &&
        q('[data-rq-scope]').hidden && !document.activeElement.matches('[data-batch]')""")
    ), "只留匹配项并清旧备注，焦点不落在批签按钮"

    def add(jid, size):
        search(f"#{jid}")
        js("hit('[data-rq-mark]')")
        check(c, f"ready() && checked().length==={size}", "重选待签作业")

    add(1, 2)
    assert js("!q('#batch-review-note').value"), "增选不恢复旧备注"
    js("note('两条共同核对')")
    open_scope("approved", 1)
    js("""window.blockBatch=false;window.confirmButton=q('[data-scope-sign]');
          hit('[data-scope-sign]');confirmButton.click()""")
    receipt("approved", "两条共同核对", "双击只签一次原批次")
    assert js(
        "qa('.selection-receipt li').length===2 && qa('.selection-receipt li').every(x=>x.textContent.includes('还差'))"
    ), "未核对清单逐条拒绝"

    # 桌面队列每页 40 条，清除搜索后 #1 在其他页，仍在匹配范围内。
    add(1, 1)
    add(count, 2)
    search("")
    assert js(
        "!q('.rv-desk') || q('[data-rq-scope]').innerText.includes('其他页 1 条')"
    )
    js("hit('[data-batch=approved]')")
    assert js("!scope() && writes.length===2"), "跨页但全匹配直接签字"
    receipt("approved", "", "跨页回执")

    # #1 手选，另一条快捷增选。批签请求仍需分别保留两种勾选的约束。
    search("#1")
    js("""hit('[data-pick="1"]')""")
    check(c, "ready() && checked().length===1", "手选作业")
    add(count, 2)
    items = [items[0], {"job_id": 1, "base_version": items[1]["base_version"]}]
    js("window.blockBatch=true;note('驳回原版')")
    open_scope("rejected", count)
    js("""(async()=>{const {store}=await import('/js/store.js');window.restore=store.permissions;
        store.permissions=store.permissions.filter(p=>p!=='review:sign');hit('[data-scope-sign]')})()""")
    check(c, "!scope()", "撤权关闭核对")
    assert js("writes") == writes, "核对期间撤权禁止签字"
    js("import('/js/store.js').then(({store})=>{store.permissions=restore})")
    open_scope("rejected", count)
    # 只改隔离种子里的筛选外副本，大小不变。确认仍应送出原勾选版本，由服务逐条核对。
    clip = jobfiles.ensure_dirs(1)[1] / "1.mp4"
    raw = clip.read_bytes()
    clip.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    js("window.blockBatch=false;hit('[data-scope-sign]')")
    receipt("rejected", "驳回原版", "按勾选版本驳回原批次")
    assert js("""q('.selection-receipt summary').innerText.includes('驳回 · 1 条已签、1 条未签') &&
        q('.selection-receipt li').textContent.includes('#1：产物版本已变化')"""), (
        "换版项单独拒签"
    )
    rows = bc.api(queue, token)
    assert [
        (r["job_id"], s["decision"], s["note"]) for r in rows for s in r["signatures"]
    ] == [(count, "rejected", "驳回原版")], "只写入同版的作业"

    # 前两次只在浏览器中伪造 HTTP 200。最后一次在服务完成落签后中断正文读取。
    ids = [3, 2]
    items = pending_items(ids)
    for mode, label in (
        ("empty", "空正文"),
        ("duplicate", "重复作业号"),
        ("lost", "回执中断"),
    ):
        add(2, 1)
        add(3, 2)
        js("window.blockBatch=true;note('中断前的意见')")
        open_scope("rejected", 3)
        js(f"window.blockBatch=false;window.simulate='{mode}';hit('[data-scope-sign]')")
        check(
            c,
            "q('[data-selection-error]')?.innerText.includes('批量签字结果待确认')",
            f"{label}提示核对",
        )
        assert (
            js(
                "!scope() && !q('.selection-receipt') && q('#batch-review-note').value==='中断前的意见'"
            )
            and js("checked()") == ids
        ), f"{label}保留选择和意见"
        writes.append({"items": items, "decision": "rejected", "note": "中断前的意见"})
        assert js("writes") == writes, f"{label}不自动重发"
        rows = bc.api(queue, token)
        actual = [
            (r["job_id"], s["decision"], s["note"])
            for r in rows
            if r["job_id"] in ids
            for s in r["signatures"]
        ]
        if mode == "lost":
            assert js("lostStatus===200") and actual == [
                (jid, "rejected", "中断前的意见") for jid in ids
            ], "回读确认两项已经落签"
        else:
            assert not actual, "模拟回执不落签"
        js("window.simulate='';hit('[data-batch=clear]')")
    return writes


MUTATIONS = {
    "episode": (
        "current() && !store.pendingEpisodeWrite && episode === store.currentEpisodeId &&",
        "current() &&",
        "乐观切集在途不能确认旧批签",
    ),
    "scope": ("if (scope.outside.length) {", "if (false) {", "筛选外签字须先确认"),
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
