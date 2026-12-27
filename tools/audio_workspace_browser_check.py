"""隔离库音频工作区。旋钮、任务联动与草稿使用测试声信号，不触发模型。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.sent=[]; window.stopAt='';window.deny='';
const native=window.fetch.bind(window);
window.fetch=async(input,opt={})=>{
  const path=new URL(input.url||input,location.href).pathname;
  if((opt.method||'GET')!=='GET')sent.push([path,opt.body]);
  if(stopAt===path)await new Promise(r=>window.resume=r);
  if(deny===path)return new Response('{}',{status:503});
  return native(input,opt);
};
"""
)
SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def seed(token):
    from desktop_audio_sample import seed_audio
    from repositories.content import assets
    from repositories.jobs import jobs
    from repositories.audio import clips
    from db import get_conn

    def post(path, **body):
        return bc.api("/api/" + path, token, "POST", body)["id"]

    pid = post("projects", name="潮汐异动", art_style="2d")
    ep = post(f"projects/{pid}/episodes", title="海岸六镜")
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=ep))
    aid = assets.create(pid, "character", "岑听澜", "海岸", "退潮前听到异响")["id"]
    other = assets.create(pid, "character", "陆寻", "沿岸传令官", "腰间束着铜铃")["id"]
    shots = []
    for n, title in enumerate(
        [
            "海雾初开",
            "「别再往前走了。」",
            "潮汐盘上的铜铃",
            "逆光回眸",
            "潮线退却",
            "「快回船上！」",
        ]
    ):
        shots.append(
            post(
                f"episodes/{ep}/shots",
                summary=title,
                prompt=title,
                duration=[3, 2, 2, 4, 3, 4][n],
                asset_ids=[aid if n in (2, 3) else other],
            )
        )
    admin = bc.mc._admin_id()
    sounds = seed_audio(pid, ep, [(shot, None) for shot in shots], aid, admin)
    desk = f"/api/projects/{pid}/episodes/{ep}/audio/"
    tracks = bc.api(desk + "desk", token)["tracks"]
    bc.api(
        desk + "mix",
        token,
        "PATCH",
        {
            "changes": [
                dict(
                    clip_id=t["clip_id"],
                    revision=t["revision"],
                    enabled=t["clip_id"] != sounds["b"],
                    offset_ms=0,
                    gain_db=-14 if t["kind"] == "music" else -2,
                )
                for t in tracks
            ]
        },
    )
    fail = post(
        f"projects/{pid}/audio-clips",
        episode_id=ep,
        shot_id=shots[1],
        kind="dialogue",
        speaker="陆寻",
        text="别再往前走了。",
    )
    job = jobs.create(
        dict(
            project_id=pid,
            episode_id=ep,
            shot_id=shots[1],
            capability="tts",
            kind="tts",
            execution_mode="local",
            provider_code="mock",
            model_code="mock-1",
            created_by=admin,
            params={},
            pricing_snapshot=None,
        )
    )["id"]
    clips.set_job(fail, job)
    with get_conn() as c:
        c.execute(
            "UPDATE job SET status='failed',error_code='ADAPTER_ERROR',error_message='未找到本地声线',finished_at=datetime('now','localtime') WHERE id=?",
            (job,),
        )
    return dict(pid=pid, ep=ep, sid=shots[3], other=shots[1], job=job, fail=fail, sounds=sounds)


def inspect(c, token, d, shots, old=False, run="main", classic=False):
    js = c.eval

    def test(label, cond, timeout=7):
        if (
            bc.wait_for(
                c, "Boolean(" + cond + ")", timeout=timeout if run == "main" else min(timeout, 3)
            )
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js(
                        "[location.hash,window.__errs,document.activeElement.outerHTML.slice(0,80),q('#view-root')?.innerText.slice(0,350)]"
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(sel):
        js(f"q({json.dumps(sel)}).click()")

    def change(sel, value, event="change"):
        js(
            f"(()=>{{const el=q({json.dumps(sel)});el.value={json.dumps(str(value))};el.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
        )

    def shot(key):
        bc.capture(
            c, shots, ("改前-" if old else "改后-") + ("普通-" if classic else "") + str(key)
        )

    pid, eid, sid = d["pid"], d["ep"], d["sid"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    c.cmd("Page.navigate", url=bc.BASE + f"/?round={run}#audio/0/a{sid}")
    lib.wait(
        c,
        f"location.search==='?round={run}' && window.q && q('#audio-add') && !q('#audio-add').disabled",
    )
    if classic:
        test("列表默认", "!!q('table[data-records=audio]') && !q('.au-layout')")
        shot("列表")
        if old:
            return
        click("[data-au-layout]")
    test(
        "镜头定位",
        f"!!q('[data-cue=\"{sid}\"][aria-pressed=true]') && q('#audio-shot').value==='{sid}'",
    )

    for w, h, theme in SIZES if run == "main" and not classic else []:
        lib.size(c, w, h, theme)
        js("window.scrollTo(0,0);q('.page-head').scrollIntoView({block:'start'})")
        shot(w)
        geom = js(
            """(()=>{const pos=s=>Math.round(q(s)?.getBoundingClientRect().top||0);return [innerWidth,pos('[data-record]:not([hidden])'),pos('.au-side'),pos('.au-timeline'),document.documentElement.scrollWidth-innerWidth]})()"""
        )
        print("布局", geom, flush=True)
        if not old:
            test(
                f"{w} 当前分镜可见",
                """(()=>{const cell=q('.au-lenses [aria-pressed=true]').getBoundingClientRect(), lens=q('.au-lenses').getBoundingClientRect();return cell.left>=lens.left-1 && cell.right<=lens.right+1 && cell.top>=lens.top-1 && cell.bottom<=lens.bottom+1})()""",
            )
            if w <= 1060:
                for name, dest in [
                    ("timeline", ".au-timeline"),
                    ("new", ".audio-new"),
                    ("find", ".au-find"),
                    ("side", ".au-side"),
                    ("cast", ".au-cast"),
                    ("rail", ".au-rail"),
                ]:
                    test(
                        f"{w} 可点击 {name}",
                        f"""(()=>{{const b=q('[data-au-jump={name}]'),r=b.getBoundingClientRect();
                       return r.top>=49 && r.bottom<=innerHeight && document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===b}})()""",
                    )
                    click(f"[data-au-jump={name}]")
                    test(
                        f"{w} 定位 {name}",
                        f"q('{dest}').getBoundingClientRect().top>=50 && q('{dest}').getBoundingClientRect().top<innerHeight-55",
                    )
                    if name == "timeline" and w in [320, 390, 820]:
                        shot(f"直达混音-{w}")
            test(f"{w} 无横溢", "document.documentElement.scrollWidth<=innerWidth")
    if old:
        return
    lib.size(c, 1440, 900)

    def cue(num):
        click(f'.au-rail [data-cue="{num}"]')

    def sub(n):
        click(f'[data-sub="{n}"]')
        test(f"切到页签 {n}", f"q('[data-sub=\"{n}\"][aria-current=page]') && q('.au-main')")

    def back(label, expected=sid):
        test(label + "有返回入口", "q('[data-return-audio]')?.offsetWidth>0")
        click("[data-return-audio]")
        test(
            label + "返回原镜",
            f"q('.au-desk') && q('#audio-shot').value==='{expected}' && !q('#audio-add').disabled",
        )

    other = d["other"]
    js("""(async()=>{
      const {coverage}=await import('/js/workspace/audio-coverage.js');
      const selected=[[1500,3000],[500,2000],[700,350],[4500,500],[7000,3000]].map(([start_ms,duration_ms],i)=>({
        start_ms,duration_ms, id:i, text:'潮声', mix_enabled:i!==4, status:'ready'
      }));
      window.spanResult=coverage({desk:{total_ms:10000},selected,tab:1});
      const {api}=await import('/js/api.js');
      const original=api.audioDesk;
      window.corrupt=()=>{api.audioDesk=async(...args)=>{
        const value=await original(...args);
        value.tracks[0].speaker='过期的说话人';
        return value;
      }};
      window.restoreDesk=()=>{api.audioDesk=original};
    })()""")
    test("同轨重叠只计一次", "spanResult.includes('覆盖 4.500 秒 · 留白 5.500 秒')")
    js("window.corrupt()")
    click("[data-reload]")
    test(
        "拒绝字段错配的时间线", "!q('.au-layout') && q('[data-retry]') && q('[data-records=audio]')"
    )
    js("window.restoreDesk()")
    click("[data-retry]")
    test("快照恢复可重试", "q('.au-layout') && !q('[data-retry]')")
    test(
        "待配处数与台词一致",
        "q('.au-rail header').textContent.includes('2 处待配') && document.querySelectorAll('.au-lenses [data-missing=true]').length===2",
    )
    click("[data-next-gap]")
    test(
        "下一处待配为第六镜",
        "q('[data-scope]').textContent.includes('第 6 镜') && !q('[data-blank]').hidden",
    )
    click("[data-next-gap]")
    test("缺口回绕到第二镜", f"q('#audio-shot').value==='{other}' && !!q('[data-job-link]')")
    click("[data-gaps]")
    test(
        "只看待处理", "document.querySelectorAll('.au-lenses [data-cue]:not([hidden])').length===2"
    )
    click("[data-gaps]")
    cue(sid)
    click("[data-take-filter=out]")
    test(
        "只看备选",
        f"q('[data-record]:not([hidden])')?.dataset.record==='{d['sounds']['b']}' && q('[data-au-count]').textContent.includes('1/2')",
    )
    change("[data-au-search]", "不存在的角色", "input")
    test("空筛选给出恢复入口", "q('[data-au-reset]').offsetWidth>0")
    click("[data-au-reset]")
    change("[data-au-search]", "岑听澜", "input")
    test("按角色找到双版本", "q('[data-au-count]').textContent.includes('2/2')")
    change("[data-au-search]", "", "input")
    change("#audio-speaker", "我的原声", "input")
    click("[data-fill]")
    test("替换已手填的姓名须确认", "!!q('[data-d-cancel]')")
    click("[data-d-cancel]")
    test("取消后保留说话人", "q('#audio-speaker').value==='我的原声' && !q('#audio-text').value")
    change("#audio-speaker", "", "input")
    click("[data-fill]")
    change("#audio-kind", "narration")
    change("#audio-text", "第4镜的旁白草稿", "input")
    test("旁白锚点", "q('[data-au-hint]').innerText.includes('旁白从本镜')")
    test("登记按钮锁定第四镜", "q('#audio-add').textContent.includes('第 4 镜')")
    if shots:
        js("q('#audio-add').scrollIntoView({block:'center'})")
        shot("登记镜号")
    cue(other)
    test("登记按钮随浏览切镜", "q('#audio-add').textContent.includes('第 2 镜')")
    test("浏览空草稿不携带上一镜", "!q('#audio-text').value && !q('#audio-speaker').value")
    change("#audio-text", "第2镜对白草稿", "input")
    change("#audio-shot", sid)
    test(
        "已存草稿优先",
        "q('#audio-text').value==='第4镜的旁白草稿' && q('#audio-kind').value==='narration'",
    )
    click(f'.au-lane [data-cue="{other}"]')
    test(
        "时间线恢复独立输入",
        "q('#audio-text').value==='第2镜对白草稿' && q('#audio-kind').value==='dialogue'",
    )
    js(
        f"window.resume=null;window.stopAt='/api/projects/{pid}/episodes/{eid}/audio/desk';window.previousPage=q('.au-desk')"
    )
    click("[data-reload]")
    test("刷新等待时间线", "typeof window.resume==='function'")
    cue(sid)
    js("window.stopAt='';window.resume()")
    test(
        "慢刷新与切镜保持一致",
        f"q('.au-desk')!==previousPage && q('#audio-shot')?.value==='{sid}' && q('#audio-text').value==='第4镜的旁白草稿' && q('[data-scope]').textContent.includes('第 4 镜') && location.hash.endsWith('/a{sid}')",
    )
    cue(other)
    if run != "main":
        return
    click("[data-job-link]")
    test(
        "原作业详情",
        f"q('#gen-drawer:not([hidden])') && q('#gen-drawer-title').textContent.includes('#{d['job']}') && q('#gen-drawer-body').innerText.includes('未找到本地声线')",
    )
    shot("作业")
    back("生成中心", other)
    test(
        "回到原素材行",
        f"document.activeElement.dataset.record==='{d['fail']}' && q('#audio-text').value==='第2镜对白草稿'",
    )
    cue(sid)
    click("[data-au-script]")
    test(
        "分镜定位",
        f"q('[data-sid=\"{sid}\"]') && document.activeElement.closest('[data-sid]')?.dataset.sid==='{sid}'",
    )
    shot("分镜")
    back("分镜脚本")
    click("[data-au-script]")
    test("分镜更多操作", f"!!q('#shot-more-{other}')")
    click(f"#shot-more-{other}")
    click("[data-shot-audio]")
    test(
        "分镜直接配音到另一镜",
        f"q('#audio-shot')?.value==='{other}' && q('#audio-text').value==='第2镜对白草稿'",
    )
    cue(sid)
    click("[data-work]")
    test("工作台本镜", "q('.sd-head h1')?.textContent.includes('第 4 镜')")
    back("镜头工作台")
    sub(1)
    test(
        "配乐片头标识",
        "q('[data-au-hint]').innerText.includes('片头') && q('[data-record]:not([hidden])').innerText.includes('潮声渐起')",
    )
    test(
        "配乐片尾截断不多计时",
        "q('.au-coverage').innerText.includes('覆盖 18.000 秒 · 留白 0.000 秒') && q('.au-coverage').innerText.includes('截去 250 ms')",
    )
    shot("配乐")
    click("#audio-compose")
    test("成片预填本集", f"q('#cp-modal:not([hidden])') && q('#cp-ep')?.value==='{eid}'")
    click("[data-cp-cancel]")
    back("成片中心")
    test("还原配乐页签", "q('#audio-kind').value==='music'")
    sub(3)
    test("动作音效锚点", "q('#audio-scope').textContent.includes('单镜')")
    cue(0)
    test(
        "整集音效锚点",
        "q('#audio-scope').textContent.includes('整集环境音') && q('[data-au-count]').textContent.includes('2/2')",
    )
    test(
        "音效按本集剪点计时",
        "q('.au-coverage').innerText.includes('覆盖 4.300 秒 · 留白 13.700 秒')",
    )
    shot("音效")
    click("[data-au-at]")
    test("点短音定位混音区间", "q('#au-start').value==='5' && q('[data-mix-ruler]').value==='5000'")
    sub(2)
    test("画面合成边界", "q('.au-main').textContent.includes('不改变人物嘴型')")
    sub(0)
    cue(sid)
    click("[data-au-layout]")
    test(
        "切回列表保留草稿",
        "!q('.au-layout') && !!q('[data-records=audio]') && q('#audio-text')?.value==='第4镜的旁白草稿'",
    )
    click("[data-au-layout]")
    test("重进工作区保留草稿", "q('.au-layout') && q('#audio-text')?.value==='第4镜的旁白草稿'")
    js("window.deny='/api/audio/capabilities'")
    click("[data-reload]")
    test(
        "能力不可用时禁提可登记",
        "!!q('[data-retry]') && !q('[data-audio-submit]') && q('#audio-batch-submit').disabled && !q('#audio-add').disabled",
    )
    js("window.deny=''")
    click("[data-retry]")
    test("重试恢复能力", "!!q('.audio-cap-panel') && !q('[data-retry]')")
    change("#audio-text", "雾渐渐散了。\n岸边响起脚步声。", "input")
    js(f"window.stopAt='/api/projects/{pid}/audio-clips'")
    click("#audio-add")
    test("登记进行中不可重入", "window.resume && q('#audio-add').disabled")
    click("#audio-add")
    change("#audio-speaker", "下一位", "input")
    js("window.stopAt='';window.resume()")
    test(
        "登记在途更换说话人保留下一条输入",
        "q('#audio-speaker').value==='下一位' && q('#audio-text').value.startsWith('雾渐渐') && q('.au-records').textContent.includes('雾渐渐散了')",
    )
    clips = bc.api(f"/api/projects/{pid}/audio-clips", token)
    saved = [r for r in clips if r["text"].startswith("雾渐渐")]
    assert (
        len(saved) == 1
        and saved[0]["kind"] == "narration"
        and saved[0]["speaker"] == "岑听澜"
        and saved[0]["status"] == "draft"
        and saved[0]["shot_id"] == sid
        and "\n" in saved[0]["text"]
    ), saved
    print("通过 旁白仅登记一条，原镜、姓名、分行和类型准确")
    cue(other)
    js(f"window.resume=null;window.stopAt='/api/projects/{pid}/audio-clips'")
    click("#audio-add")
    test("登记第二镜等待回执", "typeof window.resume==='function' && q('#audio-add').disabled")
    cue(sid)
    test(
        "等待期间可核对第四镜",
        "q('#audio-text').value.startsWith('雾渐渐') && q('#audio-speaker').value==='下一位'",
    )
    js("window.previousPage=q('.au-desk');window.stopAt='';window.resume()")
    test(
        "异镜回执不清空当前输入",
        "q('.au-desk')!==previousPage && q('#audio-text').value.startsWith('雾渐渐') && q('#audio-speaker').value==='下一位'",
    )
    cue(other)
    test(
        "回到原镜不恢复已登记正文",
        "!q('#audio-text').value && q('.au-records').innerText.includes('第2镜对白草稿')",
    )
    clips = bc.api(f"/api/projects/{pid}/audio-clips", token)
    saved = next(r for r in clips if r["text"] == "第2镜对白草稿")
    rid = saved["id"]
    click(f'[data-audio-edit="{rid}"]')
    change("#audio-edit-speaker", "新输入", "input")
    updated = bc.api(
        f"/api/audio-clips/{rid}",
        token,
        "PATCH",
        dict(kind="dialogue", text="另一标签改写的版本。", speaker="先保存"),
    )
    assert updated["draft_version"] != saved["draft_version"]
    click("#audio-edit-save")
    test(
        "双标签冲突保留未提交输入",
        "q('#audio-edit-error').textContent.includes('别处修改') && !q('#audio-edit').hidden && q('#audio-edit-speaker').value==='新输入' && q('#audio-edit-text').value==='第2镜对白草稿'",
    )
    clips = bc.api(f"/api/projects/{pid}/audio-clips", token)
    assert next(r for r in clips if r["id"] == rid)["text"] == "另一标签改写的版本。"
    shot("冲突")
    click("#audio-edit-cancel")
    click("[data-reload]")
    test("刷新确认另一页已保存", "q('.au-records').innerText.includes('另一标签改写的版本。')")
    fixture = next(r for r in clips if r["id"] == d["sounds"]["a"])
    js(f"""(async()=>{{
      const blob=await (await fetch('/files/'+{json.dumps(fixture["path"])})).blob(), files=new DataTransfer();
      files.items.add(new File([blob],'clip.wav',{{type:'audio/wav'}}));
      window.stopAt='/api/audio-clips/{rid}/upload';window.resume=null;
      const input=window.toUpload=q('[data-audio-upload="{rid}"]');
      input.files=files.files;
      input.dispatchEvent(new Event('change',{{bubbles:true}}));
    }})()""")
    test(
        "导入过程中按钮有反馈且不可重复选择",
        """window.resume && toUpload.disabled && toUpload.previousElementSibling.getAttribute('aria-busy')==='true' &&
        toUpload.previousElementSibling.innerText.includes('导入中')""",
    )
    js("window.stopAt='';window.resume()")
    test(
        "实际导入后当前镜可试听",
        f"""q('[data-solo="{rid}"]')?.offsetWidth>0 && q('[data-record="{rid}"]').innerText.includes('已就绪')""",
    )
    clips = bc.api(f"/api/projects/{pid}/audio-clips", token)
    imported = next(r for r in clips if r["id"] == rid)
    assert (
        imported["status"] == "ready"
        and imported["shot_id"] == other
        and imported["text"] == updated["text"]
        and not imported["job_id"]
    )

    test("未调用生成也未入队", "!sent.some(([p])=>/submit|lip-sync|batch-tts|\\/jobs$/.test(p))")
    test("无脚本异常", "!window.__errs?.length")


MUTATIONS = [
    ("views/audio-target.js", "登记 · ${dest}", "登记素材", "登记按钮锁定第四镜"),
    (
        "views/audio.js",
        "selection.shot = audioShotFor(project.id,episode?.id);",
        "",
        "慢刷新与切镜保持一致",
    ),
    ("workspace/audio-coverage.js", "end-Math.max(start,edge)", "end-start", "同轨重叠只计一次"),
    ("workspace/audio-desk.js", "t.speaker!==c.speaker ||", "", "拒绝字段错配的时间线"),
    (
        "workspace/audio-desk.js",
        "cues.slice(i+1).concat(cues.slice(0,i+1))",
        "cues",
        "下一处待配为第六镜",
    ),
    ("workspace/audio-desk.js", "el.dataset.take!==filter", "false", "只看备选"),
    ("workspace/audio-desk.js", "browse:true", "browse:false", "浏览空草稿不携带上一镜"),
    ("views/audio-target.js", "valid ? prior : fallback", "fallback || prior", "已存草稿优先"),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--before", type=Path)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--classic", action="store_true")
    p.add_argument("--mutations", action="store_true")
    args = p.parse_args()
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if args.classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
    )
    with tempfile.TemporaryDirectory() as tmp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(tmp) / "front")
            if args.mutations
            else args.before
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            d = seed(token)
            bc.viewport(c, 1440, 900)
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            if args.mutations:
                for n, (module, src, change, label) in enumerate(MUTATIONS):
                    path = (front / "js" / module).resolve(strict=True)
                    assert path.is_relative_to(front.resolve())
                    clean = path.read_text()
                    assert clean.count(src) == 1, src
                    path.write_text(clean.replace(src, change))
                    try:
                        inspect(c, token, d, None, run="bad" + str(n))
                    except AssertionError as error:
                        if not error.args or error.args[0][0] != label:
                            raise
                        print("精确拦截", label, flush=True)
                    else:
                        raise AssertionError("漏拦 " + label)
                    finally:
                        path.write_text(clean)
                        c.eval("sessionStorage.clear()")
                print("恢复正向检查", flush=True)
            inspect(c, token, d, args.screenshots, bool(args.before), classic=args.classic)


if __name__ == "__main__":
    main()
