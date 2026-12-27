"""小说版本对照。在临时库、临时稿件仓库和 Chromium 中验证，无模型与 Worker。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.lookups=[];
const recordVersionFetch=window.fetch;
window.fetch=(input,opts)=>{
 const path=new URL(input.url||input,location.href).pathname;
 if(path.includes('/versions'))lookups.push(path);
 if(path.startsWith('/api/jobs')||path.includes('/ai/'))throw Error('验收不得发起生成');
 return recordVersionFetch(input,opts);
};
window.setDraft=value=>{
  const area=q('#doc-text');
  area.value=value;
  area.dispatchEvent(new Event('input',{bubbles:true}));
};
window.rangeText=()=>{
  const area=q('#doc-text');
  return area.value.slice(area.selectionStart,area.selectionEnd);
};
window.noSpill=()=>['.nv-panel','.nv-work','.nv-view','.nv-actions','.nv-sides','#doc-hist-list']
  .every(s=>q(s)&&q(s).scrollWidth<=q(s).clientWidth+1)
  && q('.nv-panel').getBoundingClientRect().bottom<=innerHeight
  && q('.nv-panel').getBoundingClientRect().top>=0;
"""
)

MODE = "[data-nv-tab=draft]"
HISTORY = "[data-nv-tab=history]"
LATEST = ".nv-entry:first-of-type"
FIRST = ".nv-entry:last-of-type"
MUTATIONS = [
    (
        "group.after.push(line.slice(1));",
        "group.after.push(line.slice(2));",
        "同一提交的前后稿与精确改动",
    ),
    (
        "offset += b[j].length + 1;",
        "offset += b[j].length;",
        "长文跳回原选区，表情完整且未覆盖正文",
    ),
    (
        "active() && pending === request && !request.signal.aborted",
        "active()",
        "旧请求返回不能盖过较新的选择",
    ),
]


def seed(token):
    import services

    pid = bc.api("/api/projects", token, "POST", {"name": "潮汐异动"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "雾港来信"})[
        "id"
    ]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    body = "\n".join(
        f"第 {i} 个夜晚，黑色的礁岩露出海面，岛上的人仍在等待那封写给灯塔的信。"
        for i in range(1, 2601)
    )
    first = (
        "远处的灯塔第一次亮起时，岑听澜听见了一声钟响。她回头看了看旧船坞，只有一只白鹭惊起，飞过灰蓝的海面。\n"
        "她在发黄的地图上画下最后一条航线，把它折成小船，放进了涨潮的港湾。\n"
        + body
        + "\n"
        "--- <img src=x onerror=alert(1)> 🌘\n潮已平。\n他收起了船锚。"
    )
    doc = services.create_document(
        pid,
        eid,
        "novel",
        "第一章 · 灯塔来信",
        first,
        "听澜",
        commit_message="灯塔来信 · 初稿",
    )
    did = doc["row"]["id"]
    assert did == 1 and len(first) > 100_000
    second = first.replace("一声钟响", "潮水深处传来的三声钟响").replace("---", "+++")
    bc.api(
        f"/api/documents/{did}/content",
        token,
        "PUT",
        {"content": second, "expected_version": doc["version"]},
    )
    commits = bc.api(f"/api/documents/{did}/versions", token)
    assert len(commits) == 2
    script = services.create_document(pid, eid, "script", "潮声", "夜，内景。", "听澜")
    assert script["row"]["id"] == 2
    return commits


def exercise(pilot, shots=None, frontend=None):
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0",
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)),
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        commits = seed(token)
        latest, first = (item["commit"] for item in commits)
        js = c.eval
        total = 0

        def check(name, condition):
            nonlocal total
            if bc.wait_for(c, f"Boolean({condition})", timeout=6) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                   q('.nv-panel')?.innerText.slice(0,410),q('#doc-text')?.value.slice(0,52),
                   document.activeElement.id,q('#view-root')?.innerText.slice(0,220)]"""),
                    )
                )
            total += 1
            print("通过", name, flush=True)

        def click(selector):
            x, y, hit = js(f"""(()=>{{
              const el=q({json.dumps(selector)});
              el.scrollIntoView({{block:'nearest',behavior:'instant'}});
              const b=el.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
              return [x,y,el.contains(document.elementFromPoint(x,y))];
            }})()""")
            assert hit, (selector, x, y)
            for event in ["mousePressed", "mouseReleased"]:
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type=event,
                    x=x,
                    y=y,
                    button="left",
                    clickCount=1,
                )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#writing/0/a1")
        check(
            ("试点" if pilot else "经典") + "打开十万字正文，未点击不请求版本",
            f"""Boolean(q('[data-read-diff]'))==={str(pilot).lower()} && visible(q('#doc-hist')) &&
            q('#doc-text')?.value.includes('第 2600 个夜晚') && !lookups.length""",
        )
        js("window.saved=q('#doc-text').value")
        click("#doc-hist")
        check(
            "只请求版本列表和最新一版",
            f"""q('.nv-panel:modal .nv-actions') &&
             lookups.length===2 && lookups[1].endsWith('/{latest}/diff') &&
             q('[data-ver][aria-pressed=true]')?.dataset.ver==='{latest}'""",
        )
        check(
            "同一提交的前后稿与精确改动",
            """q('.nv-side p').textContent.startsWith('远处') &&
           q('.nv-side mark').textContent==='一' &&
           q('.nv-side:last-child p').textContent.startsWith('远处') &&
           q('.nv-side:last-child mark').textContent==='潮水深处传来的三' &&
           q('.nv-actions span').textContent==='1 / 2' && q('[data-nv-prev]').disabled""",
        )
        check(
            "历史对照不提供覆盖或定位旧行号的操作",
            """!q('[data-nv-locate]') && !q('.nv-panel textarea') && noSpill()""",
        )
        bc.capture(c, shots, "history", delay=160)
        click("[data-nv-next]")
        check(
            "跨区块行号与正文符号保留",
            """q('.nv-side h4').innerText.includes('2603') &&
           q('.nv-side p').textContent.startsWith('--- <img') && !q('.nv-side img') &&
           q('.nv-side:last-child p').textContent.startsWith('+++ <img') &&
           q('[data-nv-next]').disabled && !q('#doc-diff').innerText""",
        )
        click(".nv-view summary")
        check(
            "按需查看完整原始补丁",
            f"""q('#doc-diff').textContent.includes('{latest}') &&
             q('#doc-diff').textContent.includes('++++ <img')""",
        )
        click("[data-nv-prev]")
        click(FIRST)
        check(
            "首版大段新增未截断，一次只渲染一处",
            """q('.nv-label strong')?.textContent==='新增' &&
              q('.nv-side:last-child p')?.textContent.includes('他收起了船锚。') &&
              qa('.nv-side *').length<20 && noSpill()""",
        )
        click(MODE)
        check(
            "无改动草稿明确反馈",
            """q('.nv-empty')?.textContent.includes('一致') && !q('[data-nv-locate]')""",
        )
        click(HISTORY)
        check(
            "切回保留所选历史版本",
            f"""q('.nv-actions') && q('[data-ver][aria-pressed=true]').dataset.ver==='{first}'""",
        )
        js("""(async()=>{
          const {api}=await import('/js/api.js');
          window.vapi=api;
          window.readDiff=api.docDiff;
          api.docDiff=async(...args)=>{
            const result=await readDiff(...args);
            await new Promise(r=>window.releaseOld=r);
            return result;
          };
        })()""")
        click(LATEST)
        check("首个查询暂未返回", 'window.releaseOld && !q(".nv-actions")')
        js("vapi.docDiff=readDiff;void 0")
        click(FIRST)
        check("新查询先完成", """q('.nv-label strong')?.textContent==='新增'""")
        js("releaseOld()")
        check(
            "旧请求返回不能盖过较新的选择",
            """q('.nv-label strong')?.textContent==='新增' && !q('.nv-view [role=alert]')""",
        )
        js("""vapi.docDiff=async()=>{throw Error('测试离线')};void 0""")
        click(LATEST)
        check(
            "查询失败清空旧结果并保留重试",
            """q('.nv-view [role=alert]')?.innerText.includes('测试离线') &&
           visible(q('[data-nv-retry]')) && !q('.nv-sides')""",
        )
        js("vapi.docDiff=readDiff;void 0")
        click("[data-nv-retry]")
        check(
            "重试仍是所选提交",
            f"""q('.nv-side mark')?.textContent==='一' &&
            q('.nv-subtitle').textContent.includes('{latest[:8]}')""",
        )
        for w, h, theme in [
            (2560, 1440, "day"),
            (1280, 800, "night"),
            (820, 1040, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
            (844, 390, "night"),
        ]:
            lib.size(c, w, h, theme)
            check(
                f"{w}×{h} {theme} 版本操作区无横溢",
                f"""noSpill() && visible(q('[data-nv-version]'))==={str(w <= 860).lower()} &&
               visible(q('.nv-entry'))==={str(w > 860).lower()}""",
            )
        js("""q('[data-nv-version]').selectedIndex=1;
           q('[data-nv-version]').dispatchEvent(new Event('change',{bubbles:true}))""")
        check(
            "触屏选择旧版本",
            """q('.nv-label strong')?.textContent==='新增' && noSpill()""",
        )
        c.cmd(
            "Input.dispatchKeyEvent",
            type="keyDown",
            key="Escape",
            code="Escape",
            windowsVirtualKeyCode=27,
        )
        c.cmd(
            "Input.dispatchKeyEvent",
            type="keyUp",
            key="Escape",
            code="Escape",
            windowsVirtualKeyCode=27,
        )
        check(
            "Esc 关闭并恢复入口焦点",
            """!q('.nv-panel') && document.activeElement===q('#doc-hist')""",
        )
        js("""vapi.docDiff=async (...args)=>{
           const data=await readDiff(...args);
           window.switching=args[2].signal;
           await new Promise(resolve=>window.finishOld=resolve);
           return data;
        };void 0""")
        click("#doc-hist")
        check("切换文稿前有请求未返回", "window.finishOld && !switching.aborted")
        js("""(async()=>{
          const {gotoEntry}=await import('/js/goto.js');
          window.goDoc=(sub,param)=>gotoEntry({module:'writing',sub,param});
          await goDoc(1,2);
        })()""")
        check(
            "切换剧本时取消旧请求并关闭对话框",
            """switching.aborted && !q('.nv-panel') && q('#doc-text')?.value.includes('内景')""",
        )
        js("vapi.docDiff=readDiff;void 0")
        click("#doc-hist")
        check(
            "剧本仍能独立比较提交",
            """q('.nv-side:last-child p')?.textContent==='夜，内景。'""",
        )
        js("finishOld()")
        check(
            "原文延迟响应不污染剧本",
            """q('.nv-side:last-child p')?.textContent==='夜，内景。' &&
               !q('.nv-view [role=alert]') && qa('.nv-panel').length===1""",
        )
        click("[data-nv-close]")
        js("goDoc(0,1)")
        check(
            "回到原文未丢失正文", """!q('.nv-panel') && q('#doc-text')?.value===saved"""
        )
        lib.size(c, 390, 844, "night")
        js("""window.draft=saved.replace('黑色的礁岩','漆黑的礁岩').replace('🌘','🌒');
              setDraft(draft)""")
        click("#doc-hist")
        click(MODE)
        check(
            "草稿与最新保存稿对照，不覆盖未保存内容",
            """q('.nv-side mark')?.textContent==='黑色' &&
          q('.nv-side:last-child mark').textContent==='漆黑' && q('#doc-text').value===draft &&
          q('.nv-actions span').textContent==='1 / 2' && noSpill()""",
        )
        bc.capture(c, shots, "draft-mobile", delay=160)
        click("[data-nv-next]")
        check(
            "下一个改动保留完整字符",
            """q('.nv-side mark').textContent==='🌘' &&
          q('.nv-side:last-child mark').textContent==='🌒' && noSpill()""",
        )
        click("[data-nv-locate]")
        check(
            "长文跳回原选区，表情完整且未覆盖正文",
            """!q('.nv-panel') && rangeText()==='🌒' &&
            document.activeElement===q('#doc-text') && q('#doc-text').value===draft &&
            q('#doc-text').scrollTop>0""",
        )
        lib.size(c, 1280, 800)
        click("#doc-hist")
        click(MODE)
        check(
            "重开后继续读取当前草稿",
            """q('.nv-side:last-child mark')?.textContent==='漆黑'""",
        )
        js("""setDraft('新章\\n'+saved.replace('潮已平。\\n',''))""")
        check(
            "继续改稿会使旧定位失效",
            """q('.nv-view [role=alert]')?.innerText.includes('重新对照') && !q('[data-nv-locate]')""",
        )
        click("[data-nv-retry]")
        check(
            "重读后识别新增行",
            """q('.nv-label strong')?.textContent==='新增' &&
             q('.nv-side:last-child mark').textContent==='新章'""",
        )
        click("[data-nv-next]")
        check(
            "前文插入后准确识别删除行",
            """q('.nv-label strong')?.textContent==='删除' &&
             q('.nv-side mark').textContent==='潮已平。'""",
        )
        click("[data-nv-locate]")
        check(
            "纯删除定位至对应插入点",
            """!q('.nv-panel') && !rangeText() &&
           q('#doc-text').value.slice(q('#doc-text').selectionStart).startsWith('他收起')""",
        )
        saved = bc.api("/api/documents/1/content", token)
        bc.api(
            "/api/documents/1/content",
            token,
            "PUT",
            {
                "content": "其他人更新的开场。\n" + saved["content"],
                "expected_version": saved["version"],
            },
        )
        click("#doc-hist")
        click(MODE)
        check(
            "另一次写入导致保存稿变化时明确提醒",
            """q('.nv-view [role=alert]')?.textContent.includes('已更新') &&
          q('.nv-side p')?.textContent.includes('其他人') && q('#doc-text').value.startsWith('新章')""",
        )
        click("[data-nv-close]")
        check(
            "浏览与跳转未回写正文、未发起生成、无脚本异常",
            """!q('.nv-panel') &&
            !calls.some(p=>p.includes('/content')||p.includes('/jobs')) && !window.__errs.length""",
        )
        print("版本对照通过", total, "项", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--case", type=int)
    args = p.parse_args()
    if args.case is not None:
        src, bug, label = MUTATIONS[args.case]
        with bc.mutated_frontend("js/views/novel-versions.js", src, bug) as frontend:
            try:
                exercise(args.pilot, frontend=frontend)
            except AssertionError as exc:
                if (
                    not exc.args
                    or not isinstance(exc.args[0], tuple)
                    or exc.args[0][0] != label
                ):
                    raise
                print("捕获注入故障", label, flush=True)
                return
        raise AssertionError("漏检 " + label)
    exercise(args.pilot, args.screenshots)
    if args.mutations:
        for i in range(len(MUTATIONS)):
            cmd = [sys.executable, "-u", __file__, "--case", str(i)]
            subprocess.run(cmd + (["--pilot"] if args.pilot else []), check=True)


if __name__ == "__main__":
    main()
