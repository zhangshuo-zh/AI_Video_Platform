"""分镜和镜头工作台预填至生成中心。隔离空库、真实版本校验，仅本机 mock 允许建单，不启 Worker。"""

import argparse
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import production_browser_check as bc

RECORD = (
    bc.FORM_RECORDER
    + r"""
window.posts=[];
window.replies=[];
const send=window.fetch;
window.fetch=async (input,init={})=>{
  const url=new URL(input.url||input,location.href);
  if(url.origin!==location.origin)throw Error('不允许外部请求');
  const model={capability:'video',provider:'mock',backend:'local',model:'mock-1',health_state:'ok',
    models:[{code:'mock-1',params:[{name:'seconds',type:'float',default:1}]}]};
  if(url.pathname==='/api/providers/current')return Response.json([model]);
  if(url.pathname==='/api/providers/available')return Response.json([model,{...model,backend:'cloud',model:'quote',
    models:[{code:'quote',params:[]}]}]);
  if(url.pathname.startsWith('/api/precheck/shot/')){
    if(window.hold)await new Promise(r=>window.release=r);
    return Response.json({status:'通过',blocking:0,total:1,items:[{level:'通过',text:'离线预检'}]});
  }
  if(url.pathname==='/api/jobs' && init.method==='POST'){
    const body=JSON.parse(init.body);
    if(body.provider_code!=='mock'||body.execution_mode!=='local')throw Error('只允许本机模拟队列');
    posts.push(body);
    const response=await send(input,init);
    replies.push(response.status);
    return response;
  }
  return send(input,init);
};
window.fill=(sel,value,event='change')=>{
 const el=q(sel);el.value=value;el.dispatchEvent(new Event(event,{bubbles:true}));
};
"""
)


def seed(token):
    def post(path, **fields):
        return bc.api("/api/" + path, token, "POST", fields)["id"]

    pid = post("projects", name="潮声未落")
    post("projects", name="另一项目")
    for i in [1, 2]:
        eid = post(f"projects/{pid}/episodes", title=f"暮色 {i}")
        post(
            f"episodes/{eid}/shots",
            summary="海上日落",
            prompt="远景，海风。",
            duration=3,
        )
    sid = post(
        f"episodes/{eid}/shots", summary="灯塔亮起", prompt="推近，灯塔。", duration=3
    )
    assert (pid, eid, sid) == (1, 2, 3)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})


def exercise(frontend=None, before=False, screenshots=None, pilot=False):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        from repositories.jobs import jobs

        seed(token)
        js = c.eval
        tag = ("原版" if before else "修复") + ("工作区" if pilot else "经典")

        def test(name, cond):
            if bc.wait_for(c, f"Boolean({cond})", timeout=6) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,window.replies,window.posts,
                    q('#jm-error')?.innerText,q('#jm-hint')?.innerText,q('.modal:not([hidden])')?.innerText.slice(-300),
                    q('.view')?.innerText.slice(0,150)]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            test(selector, f"visible(q('{selector}'))")
            js(f"q('{selector}').click()")

        def local():
            js("fill('#jm-mode','local')")
            test(
                "仅选本机路线",
                "q('#jm-mode').value==='local' && !!q('#jm-route').selectedOptions.length",
            )

        def stale(revision, prompt):
            bc.api(
                "/api/shots/3",
                token,
                "PATCH",
                {"expected_revision": revision, "prompt": prompt},
            )

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        click('[data-gen-shot="3"]')
        test(
            "本镜预填",
            "visible(q('#jm-prompt')) && q('#jm-prompt').value==='推近，灯塔。'",
        )
        assert js("q('#job-modal').classList.contains('gp-modal')") == pilot
        local()
        js("fill('#jm-prompt','保留这句手改提示词','input')")
        bc.capture(c, screenshots, tag + "-分镜")
        stale(1, "新版本，灯塔。")
        click("#jm-submit")
        test("预填后改镜，收到建单响应", "replies.length===1")
        print(
            "过期提交 HTTP 状态、发送的版本与项目锁定",
            js(
                "[replies[0],posts[0].expected_shot_revision,q('#jm-project').disabled]"
            ),
        )
        if before:
            assert (
                js("replies[0]===202 && !posts[0].expected_shot_revision")
                and len(jobs.ids_for_project(1)) == 1
            )
            return
        test(
            "分镜过期拒绝建单",
            """replies[0]===422 && posts[0].expected_shot_revision===1 &&
            q('#jm-error').textContent.includes('分镜已变化') && q('#jm-prompt').value==='保留这句手改提示词'""",
        )
        assert not jobs.ids_for_project(1)
        test(
            "来源项目锁定", "q('#jm-project').disabled && q('#jm-project').value==='1'"
        )
        test(
            "显示镜号和可回到分镜",
            """q('#jm-heading')?.textContent.includes('第 2 镜')
            && q('#jm-back-shot')?.textContent.includes('分镜')""",
        )
        test(
            "提交冲突可见",
            """(()=>{const el=q('#jm-error'), r=el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))})()""",
        )
        bc.capture(c, screenshots, tag + "-过期")
        click("#jm-back-shot")
        test(
            "返回分镜原行",
            """location.hash.startsWith('#writing/2') &&
            document.activeElement.closest('[data-sid]')?.dataset.sid==='3'""",
        )
        click('[data-gen-shot="2"]')
        test(
            "另一镜不恢复本镜草稿",
            """q('#jm-prompt')?.value==='远景，海风。'
            && !q('#job-modal [data-draft-action=resume]')""",
        )
        click("#jm-back-shot")
        click('[data-shot-wb="3"]')
        click("#sw-generate")
        test(
            "工作台预填新版本",
            """visible(q('#jm-prompt')) && q('#jm-prompt').value==='新版本，灯塔。'
            && q('#jm-back-shot')?.textContent.includes('工作台')""",
        )
        if screenshots:
            test("草稿提示自行退场", "!q('.toast-item')")
        bc.viewport(c, 320, 568)
        local()
        js("window.hold=true")
        click("#jm-submit")
        test("预检中", "!!window.release")
        js("q('#jm-back-shot').click()")
        stale(2, "第三版，灯塔。")
        js("window.hold=false;release()")
        test(
            "工作台预检时改镜拒绝建单",
            """replies[1]===422 && posts[1].expected_shot_revision===2
            && q('#jm-error').textContent.includes('分镜已变化')""",
        )
        test(
            "窄屏提交冲突可见",
            """(()=>{const el=q('#jm-error'), r=el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))})()""",
        )
        assert not jobs.ids_for_project(1)
        for w, h in [(320, 568), (390, 844), (820, 1180)]:
            bc.viewport(c, w, h)
            test(
                "按钮可达 " + str(w),
                """qa('#jm-back-shot,#jm-cancel,#jm-submit').length===3 &&
              qa('#jm-back-shot,#jm-cancel,#jm-submit').every(el=>{
                const r=el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))
                  && r.right<=innerWidth+1 && r.bottom<=innerHeight+1})
              && q('#job-modal .modal-actions').scrollWidth<=q('#job-modal .modal-actions').clientWidth+1""",
            )
            bc.capture(c, screenshots, tag + "-工作台-" + str(w))
        bc.viewport(c, 1440, 900)
        click("#jm-back-shot")
        test("原镜头工作台", "location.hash.endsWith('/a3') && !!q('#sw-generate')")
        click("#sw-back")
        click('[data-gen-shot="3"]')
        test(
            "读取新稿并提供手动恢复",
            """q('#jm-prompt')?.value==='第三版，灯塔。'
            && visible(q('#job-modal [data-draft-action=resume]'))""",
        )
        js("fill('#jm-mode','cloud')")
        test(
            "模拟云计费与来源按钮独立",
            """visible(q('#jm-confirm')) && qa('#jm-source').length===1 &&
            q('#jm-source').tagName==='INPUT'""",
        )
        click("#jm-confirm")
        test("勾选确认", "q('#jm-confirm').checked")
        click("#job-modal [data-draft-action=resume]")
        test(
            "仅恢复手改提示词",
            "q('#jm-prompt').value==='保留这句手改提示词' && !q('#jm-confirm')?.checked",
        )
        local()
        click("#jm-submit")
        test(
            "核对后只建立一单",
            """replies[2]===202 && posts.length===3 && posts[2].expected_shot_revision===3
            && posts[2].project_id===1 && posts[2].episode_id===2 && posts[2].shot_id===3
            && posts[2].prompt==='保留这句手改提示词' && visible(q('#gen-drawer-close'))""",
        )
        assert len(jobs.ids_for_project(1)) == 1
        click("#gen-drawer-close")
        click("#gen-new")
        test(
            "独立作业可切项目且无上条来源",
            """visible(q('#jm-project')) && !visible(q('#jm-back-shot'))
            && !q('#job-modal [data-draft-action=resume]') && !window.__errs.length""",
        )
        click("#jm-cancel")
        js(
            "(async()=>{const {gotoEntry}=await import('/js/goto.js');return gotoEntry({module:'writing',sub:2})})()"
        )
        click('[data-gen-shot="3"]')
        test(
            "已提交的提示词草稿已清除，未改分镜",
            """q('#jm-prompt')?.value==='第三版，灯塔。'
            && !q('#job-modal [data-draft-action=resume]') && !window.__errs.length && posts.length===3""",
        )
        local()
        js("window.hold=true;window.release=null")
        click("#jm-submit")
        test("再次等待预检", "!!window.release")
        # 模拟写回后的分集已变，但旧表单还在等待卸载的窗口。
        js("""(async()=>{const {store}=await import('/js/store.js');
            store.currentEpisodeId=1;window.hold=false;release()})()""")
        test(
            "预检期间切集不能提交旧表单",
            """!q('#jm-submit')?.disabled && posts.length===3 && q('#jm-error').textContent.includes('切换项目或分集')
            && !window.__errs.length""",
        )
        assert len(jobs.ids_for_project(1)) == 1


MUTATIONS = [
    (
        "views/generate-submit.js",
        "body.expected_shot_revision = revision;",
        "",
        "分镜过期拒绝建单",
    ),
    (
        "views/generate.js",
        "projectSel.disabled = fixed || !!shotSource;",
        "projectSel.disabled = fixed;",
        "来源项目锁定",
    ),
    (
        "views/generate.js",
        "localPosition('editShots').workbenchReturn = shotId;",
        "localPosition('editShots').workbenchReturn = shotId - 1;",
        "返回分镜原行",
    ),
    (
        "views/generate-draft.js",
        "tabDraft('shot-prompt', projectId, episodeId, shotId)",
        "tabDraft('shot-prompt', projectId, episodeId)",
        "另一镜不恢复本镜草稿",
    ),
    (
        "workbench-generation.js",
        "shotSource:workbenchSource(s),",
        "shotSource:workbenchSource({...s, revision:s.revision + 1}),",
        "工作台预检时改镜拒绝建单",
    ),
    (
        "views/generate-draft.js",
        "if (check) check.checked = false;",
        "",
        "仅恢复手改提示词",
    ),
    (
        "views/generate-submit.js",
        "if (shotChanged()) throw new Error",
        "if (false) throw new Error",
        "预检期间切集不能提交旧表单",
    ),
]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--before", type=Path)
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--case", type=int)
    args = p.parse_args()
    if not __debug__:
        p.error("请启用断言")
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(args.pilot)),
        FASTVIDEO_AUTO_START_WORKER="0",
    )
    if args.case is not None:
        file, source, change, label = MUTATIONS[args.case]
        with bc.mutated_frontend("js/" + file, source, change) as temp:
            try:
                exercise(temp)
            except AssertionError as exc:
                if not exc.args or exc.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("漏拦 " + label)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-B", "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, bool(args.before), args.screenshots, args.pilot)
