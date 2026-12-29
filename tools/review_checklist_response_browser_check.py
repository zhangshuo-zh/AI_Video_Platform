"""隔离双视频作业。清单返回 HTTP 200 但内容异常时，审核中心和单镜必须撤回放行，只用 GET 恢复。"""

import json
import os
import shutil
from contextlib import closing

import production_browser_check as bc
from artifact_binding_browser_check import seed

RECORDER = bc.FORM_RECORDER + r"""
window.reviewCalls = [];
window.injected = [];
const realFetch = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input.url || input, location.href);
  if (url.origin !== location.origin || !/^\/api\/jobs\/(?:\d+\/review-(?:checklist|sign)|review-batch)$/.test(url.pathname))
    return realFetch(input, init);
  const request = (init?.method || input.method || 'GET') + ' ' + url.pathname + url.search;
  reviewCalls.push(request);
  const fault = window.checklistFault;
  if (!fault || request !== fault.request) return realFetch(input, init);
  window.checklistFault = null;
  // 真实请求先完成，绝不替换服务器错误。只有目标件的成功响应可用于模拟异常。
  const response = await realFetch(input, init);
  if (response.status !== 200) return response;
  const data = await response.json();
  if (data.can_approve !== true || data.artifact_index !== 1) throw Error('种子清单不可签字');
  injected.push(fault.name);
  if (fault.patch === 'empty') {
    data.human = [];
    data.counts.human_required = data.counts.human_done = 0;
  } else if (fault.patch === 'stale') {
    const item = data.human.find(h => h.code === 'content.motion_ok');
    item.state = item.state === 'pass' ? 'issue' : 'pass';
    item.state_label = item.state === 'pass' ? '合格' : '不合格';
    data.issues = item.state === 'pass' ? [] : [item.code];
    data.counts.human_issues = data.issues.length;
  } else if (fault.patch === null) return Response.json({});
  else Object.assign(data, fault.patch);
  return Response.json(data, {status:200});
};
window.approvals = () => qa('#job-review-detail [data-jsign=approved], #sw-review-target [data-jsign=approved]');
window.retryCheck = () => q('[data-check-retry], #sw-check-retry');
window.motion = state => q('[data-check="content.motion_ok"][data-state=' + state + ']');
"""


def check_page(c, route, path, job_id, version, approval_count):
    bc.mc.go(c, bc.BASE + route)
    expected_calls = []
    injected = []

    def wait(condition, label):
        assert bc.wait_for(c, condition, 8) is True, (
            route, label, c.eval("[location.hash, reviewCalls, injected, __errs]"),
        )

    def verify_requests():
        assert c.eval("reviewCalls") == expected_calls, "只能按操作读写当前件清单，禁止重发或签字"
        assert c.eval("injected") == injected, "故障必须命中真实 HTTP 200 回执"
        assert c.eval("__errs") == []

    def fault(method, name, patch):
        expected_calls.append(f"{method} {path}")
        injected.append(name)
        spec = {"request": expected_calls[-1], "name": name, "patch": patch}
        c.eval(f"window.checklistFault = {json.dumps(spec)}")

    def recover(state):
        wait(f"""visible(retryCheck()) && !q('[data-check]') &&
            approvals().length === {approval_count} && approvals().every(b => b.disabled)""",
             f"{injected[-1]} 应撤回所有通过入口并允许重读")
        c.eval("approvals().forEach(b => b.click())")
        verify_requests()
        expected_calls.append(f"GET {path}")
        c.eval("retryCheck().click()")
        wait(f"""!retryCheck() && motion('{state}')?.getAttribute('aria-pressed') === 'true' &&
            approvals().length === {approval_count} && approvals().every(visible)""",
             f"{injected[-1]} 应重读已入库的 {state} 并恢复通过")
        verify_requests()

    wait("""q('[data-review-file]')?.value === '' &&
        q('[data-review-file]').options.length === 3""", "双视频待选件")
    fault("GET", "首次读取错件", {"artifact_index": 0})
    c.eval("""q('[data-review-file]').value = '1';
        q('[data-review-file]').dispatchEvent(new Event('change', {bubbles:true}))""")
    recover("pass")
    wait(f"""q('[data-issue-screen] video')?.src.endsWith('/jobs/{job_id}/artifacts/1') &&
        q('[data-review-file]').value === '1'""", "正在查看第二件")
    c.eval("""window.playerBefore = q('[data-issue-screen] video');
        window.noteBefore = q('#job-review-note, #sw-review-note');
        noteBefore.value = '保留本件意见';
        noteBefore.dispatchEvent(new Event('input', {bubbles:true}))""")

    # 每次都从可通过开始，交替切换一项结论，重读必须显示新值，不能用旧清单解锁。
    wrong_version = ('1' if version[0] == '0' else '0') + version[1:]
    state = "pass"
    for name, patch in (
        ("空对象", None),
        ("非布尔放行", {"can_approve": "false"}),
        ("错作业", {"job_id": job_id + 1}),
        ("错版本", {"version": wrong_version}),
        ("错件", {"artifact_index": 0}),
        ("丢失自动检查", {"auto": []}),
        ("空必看项", "empty"),
        ("同版本旧结论", "stale"),
        ("缺少人工项", {"human": None}),
        ("必看进度不符", {"counts": {"human_done": 0, "human_required": 0}}),
    ):
        state = "issue" if state == "pass" else "pass"
        assert c.eval(f"visible(motion('{state}')) && approvals().every(visible)") is True
        fault("POST", name, patch)
        c.eval(f"motion('{state}').click()")
        recover(state)
        assert c.eval("""playerBefore === q('[data-issue-screen] video') &&
            noteBefore === q('#job-review-note, #sw-review-note') &&
            noteBefore.value === '保留本件意见' && q('[data-review-file]').value === '1'""") is True
    print("通过", route, "、".join(injected), "均阻止通过，GET 恢复且无重复写入或签字", flush=True)


def main():
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    with bc.isolated_browser(RECORDER) as (c, token), closing(c.s):
        shot_id, job_id, _, _ = seed(token)
        bc.viewport(c, 1440, 900)
        review = f"/api/jobs/{job_id}/review"
        path = review + "-checklist?artifact_index=1"
        version = bc.api(review, token)["base_version"]
        items = [{"code": row["code"], "state": "pass"} for row in bc.api(path, token)["human"]]
        for route, approvals in ((f"/#review/1/a{job_id}", 2), (f"/#shot/0/a{shot_id}", 1)):
            ready = bc.api(path, token, "POST", {"base_version": version, "items": items})
            assert ready["can_approve"] is True and ready["artifact_index"] == 1
            check_page(c, route, path, job_id, version, approvals)
            assert not bc.api(review, token)["signatures"]
            assert not bc.api(path, token)["issues"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不允许关闭断言")
    main()
