"""在隔离库用真实项目成员核验文档和产物审核的只读、提权、收权与版本失配。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from operations_browser_check import bc, session

RECORDER = (
    bc.FORM_RECORDER
    + r"""
window.reviewWrites=[];window.allowReviewWrites=false;
const send=window.fetch;
window.fetch=(input,opts={})=>{
 const url=new URL(input.url||input,location.href);
 if (!['GET','HEAD'].includes(opts.method||input.method||'GET')){
    if(!url.pathname.startsWith('/api/'))throw Error('非本机测试请求');
    reviewWrites.push(url.pathname);
    if(!allowReviewWrites || !/^\/api\/documents\/\d+\/review-(gate|sign)$/.test(url.pathname))
       return Promise.resolve(new Response(JSON.stringify({detail:'只读断言已拦截越权写入'}),{status:403}));
 }
 return send(input,opts);
};
"""
)


def sample_image(pid):
    import jobfiles
    from generation_steps_browser_check import PNG
    from repositories.jobs import jobs

    job = jobs.create(
        {
            "project_id": pid,
            "capability": "image",
            "kind": "image",
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "mock-1",
            "adapter_version": "mock",
            "prompt_snapshot": "审核",
            "params": {},
            "input_refs": [],
            "created_by": bc.mc._admin_id(),
        }
    )["id"]
    assert jobs.claim_next("review-access", 60)["id"] == job
    _, folder = jobfiles.ensure_dirs(job)
    image = folder / "sample.png"
    image.write_bytes(PNG)
    jobs.succeed(job, "review-access", "", [jobfiles.relative(image)], 10)
    return job


def check(c, admin):
    member = session("inspector", "viewer")
    me = bc.api("/api/auth/me", member)
    role = next(r for r in bc.api("/api/roles", admin) if r["code"] == "viewer")
    assert "review:read" in me["permissions"] and "review:sign" not in me["permissions"]
    pid = bc.api(
        "/api/projects",
        admin,
        "POST",
        {"name": "只读验收", "member_ids": [me["user"]["id"]]},
    )["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", admin, "POST", {"title": "潮汐"})[
        "id"
    ]
    doc = bc.api(
        f"/api/projects/{pid}/documents",
        admin,
        "POST",
        {"kind": "novel", "title": "初稿", "content": "孤舟靠岸。"},
    )["id"]
    job = sample_image(pid)
    bc.api("/api/context", member, "PUT", {"project_id": pid, "episode_id": eid})
    c.cmd(
        "Network.setCookie",
        name="fv_session",
        value=member,
        url=bc.BASE,
        path="/",
        httpOnly=True,
    )
    bc.viewport(c, 390, 844)
    c.cmd("Page.navigate", url=f"{bc.BASE}/#review/0/adoc-{doc}")
    js = c.eval
    results = {}

    def wait(expr):
        assert bc.wait_for(c, "Boolean(" + expr + ")", timeout=10) is True, (
            expr,
            js(
                "[location.hash,window.__errs,window.reviewWrites,q('#view-root')?.innerText.slice(-240)]"
            ),
        )

    def test(name, expr):
        results[name] = js("Boolean(" + expr + ")") is True
        print("PASS" if results[name] else "FAIL", name, flush=True)

    def permission(grant):
        perms = role["permissions"] + (["review:sign"] if grant else [])
        bc.api(
            f"/api/roles/{role['id']}/permissions", admin, "PUT", {"permissions": perms}
        )
        assert js("state.loadMe().then(()=>state.can('review:sign'))") is grant

    def navigate(sub=0):
        param = str(job) if sub else json.dumps(f"doc-{doc}")
        js(f"route.renderView('review',{{sub:{sub},param:{param}}})")
        wait(
            "q('[data-review-checks] [data-check]')"
            if sub
            else "q('#review-detail h2')"
        )

    wait("document.querySelector('#review-detail h2')")
    js(
        """(async()=>{window.state=(await import('/js/store.js')).store;window.route=await import('/js/router.js')})()"""
    )
    test(
        "noFirst",
        "!q('#review-first') && q('[data-review-readonly]')?.textContent.includes('仅可查看')",
    )
    js("q('#review-first')?.click()")
    test("noFirstRequest", "!reviewWrites.length")
    navigate(1)
    test(
        "noArtifactWrite",
        "!q('[data-jsign],[data-pick],[data-check]:enabled,#job-review-note') && q('#view-root').innerText.includes('查看权限')",
    )
    js("qa('[data-check]').forEach(b=>b.click())")
    test("noArtifactRequest", "!reviewWrites.length")
    permission(True)
    navigate()
    js("allowReviewWrites=true;q('#review-first').click()")
    wait("q('#review-rerun') && q('[data-sign=approved]')")
    test(
        "firstGranted",
        "reviewWrites.length===1 && reviewWrites[0].endsWith('/review-gate')",
    )
    js(
        "q('#review-note').value='仅本次登录'; q('#review-note').dispatchEvent(new Event('input'));allowReviewWrites=false;reviewWrites=[]"
    )
    permission(False)
    js("qa('#review-rerun,[data-rerun],[data-sign]').forEach(b=>b.click())")
    test("revokedRequest", "!reviewWrites.length")
    navigate()
    test(
        "noRerun",
        "q('[data-review-readonly]') && !q('#review-rerun,[data-rerun],[data-sign],#review-note')",
    )
    js("qa('#review-rerun,[data-rerun],[data-sign]').forEach(b=>b.click())")
    test("noRerunRequest", "!reviewWrites.length")
    permission(True)
    navigate()
    test("noOtherDraft", "q('#review-note').value===''")
    js(
        "allowReviewWrites=true; q('[data-sign=approved][data-anchor=document]').click()"
    )
    wait("q('.rev-doc-sign .chip')")
    path = f"/api/documents/{doc}/review-gate"
    assert bc.api(path, member)["counts"]["approved"] == 1
    test(
        "signed", "reviewWrites.length===1 && reviewWrites[0].endsWith('/review-sign')"
    )
    content = f"/api/documents/{doc}/content"
    version = bc.api(content, admin)["version"]
    bc.api(
        content,
        admin,
        "PUT",
        {"content": "潮声渐渐远了。", "expected_version": version},
    )
    navigate()
    test(
        "staleCanRerun",
        "q('#review-rerun') && !q('[data-sign]') && q('#review-detail').innerText.includes('已失配')",
    )
    js("q('#review-rerun').click()")
    wait("!!q('[data-sign]')")
    assert not bc.api(path, member)["stale"]
    test(
        "rerunGranted",
        "reviewWrites.length===2 && reviewWrites[1].endsWith('/review-gate')",
    )
    navigate(1)
    js("q('[data-pick]').click()")
    wait("!!q('[data-batch]') && !!q('[data-jsign=returned]') && !!q('[data-check]')")
    test("artifactGranted", "q('[data-pick]').checked && !!q('[data-check]:enabled')")
    permission(False)
    js(
        "allowReviewWrites=false;reviewWrites=[];q('[data-batch=approved]').click();q('[data-jsign=returned]').click();q('[data-check]').click()"
    )
    test("artifactRevokedRequest", "reviewWrites.length===0")
    permission(True)
    navigate(1)
    test("batchCleared", "!q('[data-pick]').checked && !q('[data-batch]')")
    test("noErrors", "!window.__errs.length")
    print(json.dumps(results))
    return all(results.values())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frontend", type=Path)
    p.add_argument("--mutations", action="store_true")
    args = p.parse_args()
    if args.mutations and args.frontend:
        p.error("反向复核请使用工作区默认前端")
    if not __debug__:
        p.error("请启用断言")
    with bc.isolated_browser(
        RECORDER, frontend=args.frontend.resolve() if args.frontend else None
    ) as (c, admin):
        ok = check(c, admin)
    if not ok:
        return 1
    if args.mutations:
        tests = [
            (
                'canRun() ? \'<p><button class="btn primary" id="review-first"',
                'true ? \'<p><button class="btn primary" id="review-first"',
                "noFirst",
            ),
            (
                'canRun() ? \'<button class="btn sm" id="review-rerun"',
                'true ? \'<button class="btn sm" id="review-rerun"',
                "noRerun",
            ),
            (
                "if (!canRun() || btn.disabled) return;",
                "if (btn.disabled) return;",
                "revokedRequest",
            ),
        ]
        for before, after, name in tests:
            with bc.mutated_frontend("js/views/review.js", before, after) as path:
                result = subprocess.run(
                    [sys.executable, "-B", __file__, "--frontend", path],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=160,
                )
                assert (
                    result.returncode == 1
                    and "FAIL " + name in result.stdout.splitlines()
                ), (result.stdout, result.stderr)
                print("DETECTED", name, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
