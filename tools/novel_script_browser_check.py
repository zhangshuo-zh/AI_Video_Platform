"""小说→改编→返回。临时空库、隔离工作区、真实 Chromium，禁止提交生成作业。"""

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
    + """
window.sent = []; window.quotes = []; window.hideChapter = false;
window.fixtureDrafts = []; window.previewFixture = false;
const novelFetch = window.fetch.bind(window);
window.fetch = async (input, options={}) => {
  const u=new URL(input.url||input,location.href), p=u.pathname;
  if (previewFixture && p==='/api/projects/1/draft-jobs' && options.method==='POST') {
    fixtureDrafts.push(JSON.parse(options.body));
    return Response.json({job_id:321,status:'queued'});
  }
  if (previewFixture && p==='/api/projects/1/draft-jobs/321') {
    return Response.json({job_id:321,status:'succeeded',ready:true,title:'离线改编预览',content:'港口 · 日 外'});
  }
  if ((options.method||'GET')!=='GET') {
    sent.push([p,options.body]);
    if (p.includes('jobs') || p.includes('generations')) throw Error('禁止生成');
  }
  if (p.endsWith('/draft-options')) {
    quotes.push(u.searchParams);
    return Response.json({execution_mode:'local',provider:'offline',model:'fixture',health_state:'ok',
      context_chars:42, source:'隔离计价',currency:'CNY',estimated_quantity:0,unit:'token',unit_price_micros:0});
  }
  const response=await novelFetch(input,options);
  if(hideChapter && p.endsWith('/documents') && !u.search && (options.method||'GET')==='GET')
    return Response.json((await response.json()).filter(d=>d.id!==2));
  return response;
};
"""
)


def seed(token):
    api = bc.api
    project = api("/api/projects", token, "POST", {"name": "雾港"})
    assert project["id"] == 1
    for seq in (1, 2):
        episode = api("/api/projects/1/episodes", token, "POST", {"title": f"夜航{seq}"})
        assert episode["id"] == seq
    api("/api/context", token, "PUT", {"project_id": 1, "episode_id": 1})
    for doc_id, (episode_id, kind, content) in enumerate(
        [
            (1, "novel", "第一章 旧城"),
            (1, "novel", "第二章 灯塔"),
            (1, "script", "第一版 旧城"),
            (1, "script", "第二版 灯塔"),
            (2, "script", "跨集 不应出现"),
            (None, "novel", "共用稿 海图"),
        ],
        1,
    ):
        doc = api(
            "/api/projects/1/documents",
            token,
            "POST",
            {
                "episode_id": episode_id,
                "kind": kind,
                "title": "雾港" + "Wind" * 19 if doc_id == 6 else "同名 · 雾港",
                "content": content,
            },
        )
        assert doc["id"] == doc_id


def exercise(pilot, frontend=None, screenshots=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)),
        FASTVIDEO_AUTO_START_WORKER="0",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def snap(key):
            if screenshots:
                bc.capture(c, screenshots, ("试点-" if pilot else "经典-") + key)

        def check(name, condition):
            if bc.wait_for(c, f"Boolean({condition})", timeout=8) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                q('#view-root')?.innerText.slice(0,280),q('dialog[open]')?.innerText.slice(0,180),
                q('#nd-modal:not([hidden])')?.innerText.slice(0,160),
                q('#doc-text')?.value.slice(0,32),q('#ref-drawer-doc')?.value,q('#ref-drawer-body')?.value,
                document.activeElement.id]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            x, y, hit = js(f"""(async()=>{{
              const el=q({json.dumps(selector)});
              if (!el || el.disabled) return [0,0,false];
              el.scrollIntoView({{block:'center',behavior:'instant'}});
              await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
              const b=el.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
              return [x,y,el.contains(document.elementFromPoint(x,y))];
            }})()""")
            assert hit, (
                selector,
                x,
                y,
                js(f"document.elementFromPoint({x},{y})?.outerHTML.slice(0,160)"),
            )
            for event in ["mousePressed", "mouseReleased"]:
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type=event,
                    x=x,
                    y=y,
                    button="left",
                    clickCount=1,
                )

        def enter(selector, value):
            js(f"""(()=>{{const el=q({json.dumps(selector)});el.value={json.dumps(value)};
              el.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")

        def choose(count=2):
            click("[data-novel-script]")
            check(
                "同名剧本只列当前集",
                f"""visible(q('dialog[open] [data-open-script="4"]')) &&
              visible(q('[data-open-script="3"]')) && qa('[data-open-script]').length==={count} &&
              q('.novel-script-options').innerText.includes('第 1 集')""",
            )
            check(
                "弹窗不横溢",
                "q('dialog[open]').scrollWidth<=q('dialog[open]').clientWidth+1",
            )

        def create():
            choose()
            click("[data-new-script]")
            check(
                "默认手写，不自动起草",
                """visible(q('#nd-body')) &&
              q('#nd-head').innerText.includes('#2') && q('#nd-title').value.endsWith('剧本') &&
              document.activeElement.id==='nd-tab-manual'""",
            )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#writing/0/a2")
        check(
            "打开第二份同名原章",
            """visible(q('[data-novel-script]')) && q('#doc-text').value.includes('第二章')""",
        )
        enter("#doc-text", "第二章 灯塔 · 甲版")
        click("[data-novel-script]")
        check(
            "原章未保存时阻断并保留正文",
            """q('.novel-script-options')?.innerText.includes('未保存') &&
          !q('[data-new-script]') && q('#doc-text').value.endsWith('甲版')""",
        )
        click("dialog[open] [value=cancel]")
        click("#doc-save")
        check(
            "保存后允许再次改编",
            """visible(q('#doc-save')) && q('#doc-dirty')?.innerText.includes('一致')""",
        )
        choose()
        check(
            "展示真实短版本",
            "/版本 [0-9a-f]{8}/.test(q('.novel-script-source').textContent)",
        )
        snap("改编剧本-选择")
        click('[data-open-script="4"]')
        check(
            "精确打开同名剧本与已保存原章",
            """location.hash==='#writing/1/a4' &&
          visible(q('[data-return-novel]')) && q('#doc-text').value.includes('第二版') &&
          q('#ref-drawer-doc')?.value==='2' && q('#ref-drawer-body').value.includes('甲版') &&
          q('#ref-drawer-doc').selectedOptions[0].textContent.includes('#2')""",
        )
        snap("改编剧本-原章对照")
        enter("#doc-text", "临时剧本草稿")
        click("[data-return-novel]")
        check("有改动时触发离开守卫", "visible(q('.modal [data-keep]'))")
        click(".modal [data-cancel]")
        check("取消留在剧本", "!q('[data-keep]') && q('#doc-text').value==='临时剧本草稿'")
        click("[data-return-novel]")
        check("再次返回仍有保护", "visible(q('.modal [data-keep]'))")
        click(".modal [data-keep]")
        check(
            "暂存后回到准确章节",
            "location.hash==='#writing/0/a2' && q('#doc-text').value.includes('甲版')",
        )
        choose()
        click('[data-open-script="4"]')
        check(
            "暂存的剧本没有被原文覆盖",
            "q('#doc-text')?.value==='临时剧本草稿' && visible(q('[data-return-novel]'))",
        )
        click("[data-return-novel]")
        check("恢复稿仍受保护", "visible(q('.modal [data-save]'))")
        click(".modal [data-save]")
        check(
            "保存剧本后回原章",
            "location.hash==='#writing/0/a2' && visible(q('[data-novel-script]'))",
        )
        assert bc.api("/api/documents/4/content", token)["content"].strip() == "临时剧本草稿"

        lib.size(c, 390, 844, "night")
        create()
        snap("改编剧本-手机新建")
        enter("#nd-body", "新剧本 · 海雾")
        click("#nd-cancel")
        js("""(async()=>{const {renderView}=await import('/js/router.js');
          await renderView('writing',{sub:0,param:1})})()""")
        check("切至另一同名原章", "q('#doc-text')?.value.includes('第一章')")
        choose()
        click("[data-new-script]")
        check(
            "另一原章不恢复错稿",
            """visible(q('#nd-body')) && q('#nd-head').innerText.includes('#1') &&
          !q('#nd-body').value && !q('#nd-pane-manual [data-draft-action]')""",
        )
        click("#nd-cancel")
        js("""(async()=>{const {renderView}=await import('/js/router.js');
          await renderView('writing',{sub:0,param:2})})()""")
        check("重回原章", "q('#doc-text')?.value.includes('甲版')")
        create()
        check("改编草稿可恢复", "visible(q('#nd-pane-manual [data-draft-action=resume]'))")
        click("#nd-pane-manual [data-draft-action=resume]")
        check(
            "恢复的是本章手写剧本",
            "q('#nd-body').value==='新剧本 · 海雾' && !quotes.length",
        )
        click("#nd-tab-ai")
        check(
            "AI 锁定原章并以剧本询价",
            """visible(q('#nd-draft-submit')) &&
          q('[data-nd-ref-doc="2"]')?.checked && q('[data-nd-ref-doc="2"]').disabled &&
          quotes.at(-1)?.get('kind')==='script' && quotes.at(-1)?.get('episode_id')==='1' &&
          quotes.at(-1).getAll('ref_doc_ids').join(',')==='2'""",
        )
        click("#nd-tab-manual")
        check(
            "模式切换保留剧本草稿",
            "q('#nd-body').value==='新剧本 · 海雾' && visible(q('#nd-save'))",
        )
        click("#nd-save")
        check(
            "创建后同屏对照正确原文",
            """location.hash==='#writing/1/a7' &&
          visible(q('[data-return-novel]')) && q('#doc-text')?.value.includes('新剧本 · 海雾') &&
          q('#ref-drawer-doc')?.value==='2' && q('#ref-drawer-body').value.includes('甲版')""",
        )
        created = bc.api("/api/documents/7", token)
        assert created["kind"] == "script" and created["episode_id"] == 1
        click("[data-return-novel]")
        check(
            "手机返回原章",
            "location.hash==='#writing/0/a2' && visible(q('[data-novel-script]'))",
        )
        lib.size(c, 820, 1024, "day")
        choose(3)
        js("window.hideChapter=true")
        click('[data-open-script="4"]')
        check(
            "切页后原章消失不回退别稿",
            "q('#ref-drawer-body')?.value.includes('原章已移走') && q('#ref-drawer-doc').value===''",
        )
        js("window.hideChapter=false")
        click("[data-return-novel]")
        check(
            "平板返回原章",
            "location.hash==='#writing/0/a2' && visible(q('[data-novel-script]'))",
        )
        choose(3)
        click("[data-new-script]")
        check("再次新建", "visible(q('#nd-tab-ai'))")
        click("#nd-tab-ai")
        check("再次询价就绪", "visible(q('#nd-draft-submit'))")
        path = "/api/documents/2/content"
        saved = bc.api(path, token)
        bc.api(
            path,
            token,
            "PUT",
            {"content": "他处修改", "expected_version": saved["version"]},
        )
        click("#nd-draft-submit")
        check(
            "起草前原章变化时阻断",
            "q('#nd-error')?.innerText.includes('原章内容已变化')",
        )
        assert not js("sent.some(([p])=>p.includes('jobs')||p.includes('generations'))")
        click("#nd-tab-manual")
        click("#nd-cancel")
        click("[data-novel-script]")
        check(
            "版本不符不进入任何剧本",
            """q('.novel-script-options')?.innerText.includes('原章内容已变化') &&
            !q('[data-open-script]') && !q('[data-new-script]')""",
        )
        click("dialog[open] .novel-script-options button")
        check("刷新最新原章后可重试", "q('#doc-text')?.value.startsWith('他处修改')")
        # 仅这一条让浏览器内部生成本地固定回执。严禁把起草请求转给服务端。
        js("window.previewFixture=true")
        choose(3)
        click("[data-new-script]")
        check("重新核对后允许改编", "visible(q('#nd-tab-ai'))")
        click("#nd-tab-ai")
        check("离线预览报价就绪", "visible(q('#nd-draft-submit'))")
        click("#nd-draft-submit")
        check(
            "起草只引入原章，预览未落库",
            """visible(q('#nd-draft-save')) && fixtureDrafts.length===1 &&
          fixtureDrafts[0].ref_doc_ids.join(',')==='2' && fixtureDrafts[0].kind==='script' &&
          fixtureDrafts[0].episode_id===1 && fixtureDrafts[0].instruction.includes('改编') &&
          q('#nd-draft-content').value==='港口 · 日 外' &&
          sent.filter(([p])=>p==='/api/projects/1/documents').length===1""",
        )
        js("window.previewFixture=false")
        enter("#nd-draft-content", "港口 · 夜 外")
        click("#nd-draft-save")
        check(
            "确认后只创建校对过的剧本并对照最新原章",
            """
          location.hash==='#writing/1/a8' && q('#doc-text')?.value.includes('港口 · 夜 外') &&
          q('#ref-drawer-doc')?.value==='2' && q('#ref-drawer-body').value.includes('他处修改')""",
        )
        saved_script = bc.api("/api/documents/8", token)
        assert saved_script["episode_id"] == 1 and saved_script["kind"] == "script"
        click("[data-return-novel]")
        check(
            "离线样例生成后返回已保存原章",
            """location.hash==='#writing/0/a2' &&
             q('#doc-text')?.value.includes('他处修改')""",
        )
        lib.size(c, 375, 812, "day")
        js("""(async()=>{const {store}=await import('/js/store.js');
          store.permissions=store.permissions.filter(p=>p!=='doc:write');
          const {renderView}=await import('/js/router.js');
          await renderView('writing',{sub:0,param:6})})()""")
        check(
            "只读共用稿",
            """q('#doc-text')?.value.includes('共用稿') && !q('#nd-modal') && visible(q('[data-novel-script]'))""",
        )
        choose(4)
        check(
            "只可对照已有剧本",
            "!q('[data-new-script]') && q('.novel-script-options').innerText.includes('共用原文')",
        )
        click('[data-open-script="4"]')
        check(
            "共用原文只读对照",
            "q('#ref-drawer-doc')?.value==='6' && q('#ref-drawer-body').value.includes('共用稿')",
        )
        check(
            "长标题返回条不横溢",
            """visible(q('[data-return-novel]')) &&
            q('.novel-script-return').scrollWidth<=q('.novel-script-return').clientWidth+1 &&
            q('.novel-script-return').getBoundingClientRect().right<=innerWidth""",
        )
        click("[data-return-novel]")
        check(
            "长标题只读返回共用稿",
            "location.hash==='#writing/0/a6' && q('#doc-text')?.value.includes('共用稿')",
        )
        assert not js("window.__errs"), js("window.__errs")
        assert js("sent.filter(([p])=>p==='/api/projects/1/documents').length===2")
        assert not js("sent.some(([p])=>p.includes('jobs')||p.includes('generations'))")
        print(
            "试点" if pilot else "经典",
            "改编往返通过，AI 预览使用浏览器固定样例，未请求生成服务",
        )


# 在隔离前端副本中将 rememberAdaptation 的 docId 改为首份同名原文，须在首次对照时报错。
MUTATIONS = [("docId: source.id", "docId: 1", "精确打开同名剧本与已保存原章")]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=["classic", "pilot"])
    parser.add_argument("--frontend", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.mutations:
        for original, change, name in MUTATIONS:
            with bc.mutated_frontend("js/views/novel-script.js", original, change) as front:
                try:
                    exercise(False, front)
                except AssertionError as err:
                    if not err.args or err.args[0][0] != name:
                        raise
                    print("精确拦截", name, flush=True)
                else:
                    raise AssertionError("漏拦 " + name)
    if args.layout:
        exercise(args.layout == "pilot", args.frontend, args.screenshots)
    else:
        for layout in ["classic", "pilot"]:
            cmd = [sys.executable, "-u", __file__, "--layout", layout]
            if args.frontend:
                cmd.extend(["--frontend", str(args.frontend)])
            if args.screenshots:
                cmd.extend(["--screenshots", str(args.screenshots)])
            subprocess.run(cmd, check=True)
