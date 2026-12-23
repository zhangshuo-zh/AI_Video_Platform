"""按画面问题返工。临时库、Chrome、FFmpeg，真实派发与入队，模拟本机提供的模型选项与预检。"""
import argparse
from pathlib import Path

import production_browser_check as bc

RECORDER = bc.FORM_RECORDER + r"""
window.posts=[];
window.resumeIssue=id=>qa('#gen-rework-drafts li').find(li=>li.querySelector('b').textContent
  .endsWith('审核问题 #'+id))?.querySelector('[data-resume-draft]');
window.launch=async (project,episode,shot,job,issue,revision)=>{
  const {issueReworkPrefill}=await import('/js/episode-work.js');
  const {gotoEntry}=await import('/js/goto.js');
  const jobPrefill=await issueReworkPrefill(project,episode,shot,job,issue,revision);
  return gotoEntry({module:'generate',project_id:project,episode_id:episode,jobPrefill});
};
const native=window.fetch;
window.fetch=async(input,init)=>{
  const path=new URL(input.url||input,location.href).pathname;
  if (path==='/api/providers/available') return Response.json([{
    capability:'video',backend:'local',provider:'mock',model:'mock-1',health_state:'ok',
    models:[{code:'mock-1',params:[{name:'media',type:'str',default:'mp4'},
      {name:'seconds',type:'float',default:1}]}]
  }]);
  if (path.startsWith('/api/precheck/shot/')) {
    if(window.hold) await new Promise(done=>window.release=done);
    return Response.json({items:[]});
  }
  if (path==='/api/jobs' && init?.method==='POST') window.posts.push(JSON.parse(init.body));
  return native(input,init);
};
"""
MUTATIONS = {
    "mix": ("episode-work.js", "return issue ? ", "return false ? ", "同一作业的两条意见不能共用草稿"),
    "stale": ("views/generate-submit.js", "if (rework?.issue) {", "if (false) {", "预检期间撤销派发须拦住提交"),
    "import": ("episode-work.js", "const params = imported ? {}", "const params = false ? {}", "导入记录不带媒体参数"),
    "origin": ("views/generate.js", "issueId: job.rework_issue_id, signal",
               "issueId: job.rework_issue_id - 1, signal", "从返工作业返回对应的原问题"),
}


def check(c, token, screenshots):
    from tests.test_m3_features import _make_approved_video

    def api(path, method="GET", data=None):
        return bc.api(path, token, method, data)

    def wait(expr, label):
        assert bc.wait_for(c, expr, timeout=10), (label, c.eval(
            "[location.hash,window.__errs,q('#jm-error')?.textContent,q('#jm-rework-context')?.textContent]"))

    def click(selector):
        wait(f"visible(q('{selector}'))", selector)
        c.eval(f"q('{selector}').click()")

    def dispatch(job_id, shot_id, note):
        uri = f"/api/jobs/{job_id}"
        version = api(uri + "/review")["base_version"]
        path = uri + "/review-issues"
        items = api(path, "POST", {"base_version": version, "artifact_index": 0, "start_ms": 350,
                                   "x": .5, "y": .4, "note": note})["items"]
        issue, = [i for i in items if i["note"] == note]
        items = api(f"{path}/{issue['id']}", "PATCH", {
            "action": "dispatch", "shot_ids": [shot_id], "revision": issue["revision"]})["items"]
        return next(i for i in items if i["id"] == issue["id"])

    def enter(shot, issue):
        job, key, revision = issue["job_id"], issue["id"], issue["revision"]
        assert c.eval(f"launch({pid},{eid},{shot},{job},{key},{revision})")
        wait(f"""visible(q('#jm-append-issue')) &&
          q('#jm-rework-context').textContent.includes('画面问题 #{key}')""", "定向打开生成草稿")

    def navigate():
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        bc.mc.go(c, bc.BASE + "/#production")
        wait("!!q('#view-root') && !!window.launch", "新页面就绪")

    pid = api("/api/projects", "POST", {"name": "问题草稿验收"})["id"]
    eid = api(f"/api/projects/{pid}/episodes", "POST", {"title": "雨夜"})["id"]
    a, b = [api(f"/api/episodes/{eid}/shots", "POST", {"summary": summary, "duration": 2})
            for summary in ["雨伞", "镜头摘要"]]
    api("/api/context", "PUT", {"project_id": pid, "episode_id": eid})
    sid = a["id"]
    jid = _make_approved_video(pid, eid, sid, bc.mc._admin_id(), "red")["id"]
    first = dispatch(jid, sid, "避免高亮 <em>反光</em>")
    second = dispatch(jid, sid, "补上伞柄")
    first_id, second_id = first["id"], second["id"]
    bc.viewport(c, 1440, 940)
    navigate()
    enter(sid, first)
    context = c.eval("q('#jm-rework-context').textContent")
    assert "0.350 秒" in context and first["note"] in context and not c.eval("!!q('#jm-rework-context em')")
    assert c.eval("q('#jm-prompt').value==='clip-red' && posts.length===0")
    bc.capture(c, screenshots, "issue-draft")
    click("#jm-append-issue")
    click("#jm-append-issue")
    assert c.eval("q('#jm-prompt').value") == "clip-red\n" + first["note"]
    click("#jm-cancel")
    navigate()
    enter(sid, second)
    assert c.eval("q('#jm-prompt').value==='clip-red' && qa('[data-resume-draft]').length===2"), "同一作业的两条意见不能共用草稿"
    click("#jm-cancel")
    bc.mc.go(c, bc.BASE + "/#generate")
    wait(f"visible(resumeIssue({first_id}))", "重新载入问题草稿")
    c.eval(f"resumeIssue({first_id}).click()")
    wait("visible(q('#jm-append-issue')) && q('#jm-prompt').value.includes('反光')", "按具体问题恢复编辑")
    print("通过 · 已审镜头两条派发意见、明确追加、转义和刷新恢复互不串稿", flush=True)

    c.eval("window.hold=true")
    click("#jm-submit")
    wait("!!window.release", "模拟模型预检延迟")
    api(f"/api/jobs/{jid}/review-issues/{first_id}", "PATCH", {
        "action": "cancel_dispatch", "revision": first["revision"]})
    c.eval("window.hold=false;release()")
    wait("!q('#jm-submit').disabled", "预检结束")
    assert c.eval("!posts.length && q('#jm-error').textContent.includes('派发范围已变更')"), "预检期间撤销派发须拦住提交"
    click("#jm-cancel")
    c.eval(f"resumeIssue({first_id}).click()")
    wait(f"visible(resumeIssue({first_id})) && q('#job-modal').hidden", "撤销后拒绝续写旧草稿")
    c.eval(f"resumeIssue({second_id}).click()")
    wait("visible(q('#jm-append-issue')) && q('#jm-rework-context').textContent.includes('补上伞柄')", "续写另一稿")
    click("#jm-submit")
    wait(f"q('#job-modal').hidden && posts.length===1 && !resumeIssue({second_id}) && !!resumeIssue({first_id})", "仅清理提交成功的一稿")
    job, = [j for j in api(f"/api/jobs?shot_id={sid}") if j["rework_of_job_id"] == jid]
    assert job["prompt_preview"] == "clip-red" and job["episode_id"] == eid
    detail = api(f"/api/jobs/{job['id']}")
    assert detail["rework_issue_id"] == second_id and detail["rework_issue_revision"] == second["revision"]
    click(f'[data-rework-issue="{second_id}"]')
    wait("visible(q('[data-iw-item][open]'))", "打开原问题清单")
    assert c.eval(f"""visible(q('[data-iw-item="{second_id}"][open]')) &&
             !q('[data-iw-item="{first_id}"]').open"""), "从返工作业返回对应的原问题"
    click("[data-iw-close]")
    assert api(f"/api/jobs/{jid}/review")["signatures"][0]["decision"] == "approved"
    assert all(not i["resolved_at"] for i in api(f"/api/jobs/{jid}/review-issues")["items"])
    print("通过 · 预检中撤销、恢复拦截、关联入队、回到原问题和保留签字", flush=True)

    # 使用真实的导入路径。文件名、媒体尺寸、时长和哈希不能填进生成参数。
    navigate()
    local = c.eval(f"""(async()=>{{
        const {{api}}=await import('/js/api.js');
        const blob=await (await fetch(api.jobArtifactUrl({jid},0))).blob();
        const file=new File([blob],'privatename.mp4',{{type:'video/mp4'}});
        return (await api.importShotMedia({b["id"]},{b["revision"]},file,'draft-check')).job_id;
    }})()""")
    third = dispatch(local, b["id"], "补光")
    enter(b["id"], third)
    assert c.eval("q('#jm-prompt').value==='镜头摘要' && q('#jm-rework-context').textContent.includes('本地导入')")
    assert c.eval("""import('/js/episode-work.js').then(({episodeDrafts})=>{
      const draft=episodeDrafts(PROJECT,EPISODE).find(d=>d.draft.jobId===IMPORTED).draft;
      return !('filename' in draft.params) && !('duration_ms' in draft.params) && !('sha256' in draft.params)
    })""".replace("PROJECT", str(pid)).replace("EPISODE", str(eid)).replace("IMPORTED", str(local))), "导入记录不带媒体参数"
    click("#jm-submit")
    wait("q('#jm-error').textContent.includes('执行路线') && !posts.length", "未选模型不提交")
    c.eval("q('#jm-route').selectedIndex=0;q('#jm-route').dispatchEvent(new Event('change',{bubbles:true}))")
    click("#jm-submit")
    wait("q('#job-modal').hidden && posts.length===1", "手动选模型后提交")
    sent, = c.eval("posts")
    assert sent["input_refs"] == [] and sent["params"] == {"media": "mp4", "seconds": 1}
    assert sent["rework_of_job_id"] == local and sent["shot_id"] == b["id"]
    assert sent["rework_issue_id"] == third["id"] and sent["rework_issue_revision"] == third["revision"]
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 导入镜头按分镜摘要起草、无隐式引用、必须手动选择模型", flush=True)


def run(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if not args.mutation:
        run(screenshots=args.screenshots)
    else:
        module, original, broken, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + module, original, broken) as copy:
            try:
                run(frontend=copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
