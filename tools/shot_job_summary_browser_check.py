"""空库、真实 HTTP 和 Chrome。验证分镜跨页摘要、按需历史、非零产物与失败提示。"""
from __future__ import annotations

import json

import production_browser_check as bc

RECORDER = r"""
window.q = s => document.querySelector(s);
window.qa = s => [...document.querySelectorAll(s)];
window.queueReads = [];
window.shotReads = [];
const original = window.fetch;
window.fetch = async (url, opts) => {
  const path = new URL(url, location.href);
  if (path.pathname === '/api/jobs') queueReads.push(Object.fromEntries(path.searchParams));
  const res = await original(url, opts);
  if (/^\/api\/episodes\/\d+\/shots$/.test(path.pathname)) {
    shotReads.push(path.search);
    if (window.hideSummary) {
      const rows = await res.json();
      return Response.json(rows.map(row => ({...row, job_summary: null})));
    }
  }
  return res;
};
"""


def seed(token):
    import jobfiles
    from db import transaction
    from repositories.jobs import jobs
    from tests.test_m3_features import _write_test_png

    def post(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    pid = post("/api/projects", name="分镜历史验收")
    eid = post(f"/api/projects/{pid}/episodes", title="第一集")
    first, second, empty = [post(f"/api/episodes/{eid}/shots", summary=name)
                            for name in ("最早一镜", "多次尝试", "尚未制作")]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    # 只构建队列历史，执行状态机不属于本检查。不启动 Worker 或任何模型。
    with transaction() as conn:
        ids = []
        for i in range(201):
            row = jobs.create({
                "project_id": pid, "episode_id": eid, "shot_id": first if not i else second,
                "capability": "image", "kind": "image", "execution_mode": "local",
                "provider_code": "mock", "model_code": "mock-1", "adapter_version": "test",
                "prompt_snapshot": "分镜历史", "input_refs": [], "params": {},
            })
            ids.append(row["id"])
            if i == 0:
                _, out = jobfiles.ensure_dirs(row["id"])
                _write_test_png(out / "still.png", color="goldenrod")
                paths = [jobfiles.relative(out / name) for name in ["log.json", "still.png"]]
                conn.execute("UPDATE job SET status='succeeded', result_paths_json=? WHERE id=?",
                             (json.dumps(paths), row["id"]))
            else:
                conn.execute("UPDATE job SET status='failed' WHERE id=?", (row["id"],))
    return first, second, empty, ids


def wait(c, expr):
    assert bc.wait_for(c, expr, timeout=6), (expr, c.eval(
        "[location.hash,window.__errs,window.shotReads,window.queueReads,document.body.innerText.slice(-530)]"))


def main():
    with bc.isolated_browser(RECORDER) as (c, token):
        first, second, empty, ids = seed(token)
        bc.mc.go(c, bc.mc.BASE + "/#writing/2")
        wait(c, f"""!!q('tr[data-sid="{first}"] .shot-jobs')""")

        def cell(sid):
            return c.eval(f"""q('tr[data-sid="{sid}"] .shot-jobs').innerText""")

        assert "已成功" in cell(first) and f"1 条 · #{ids[0]}" in cell(first), cell(first)
        assert "已失败" in cell(second) and f"200 条 · #{ids[-1]}" in cell(second), cell(second)
        assert cell(empty) == "未提交", cell(empty)
        assert c.eval("shotReads.length === 1 && shotReads[0].includes('include_jobs=true') && !queueReads.length")
        print("  OK  第 201 条作业可见，空镜头独立判断，首屏无额外队列请求")
        c.eval(f"""q('[data-shot-history="{second}"]').click()""")
        wait(c, "qa('#shot-history tbody tr').length===20")
        c.eval("q('#shot-history [data-more]').click()")
        wait(c, "qa('#shot-history tbody tr').length===40")
        history = c.eval("qa('#shot-history tbody tr').map(r=>Number(r.dataset.jobId))")
        assert history == ids[-40:][::-1], history
        reads = c.eval("queueReads")
        assert len(reads) == 2 and all(int(r["shot_id"]) == second and int(r["limit"]) == 20 for r in reads)
        assert int(reads[1]["before_id"]) == ids[-20]
        print("  OK  打开一镜历史才分页，游标翻页无漏项、无重叠")
        c.eval("q('#shot-history [data-close]').click()")
        wait(c, "q('#shot-history').hidden")
        c.eval("""q('[data-shot-view="grid"]').click()""")
        image = f"""q('.sb-card[data-sid="{first}"] .sb-card-thumb img')"""
        wait(c, f"!!{image}")
        assert c.eval(f"{image}.src.endsWith('/api/jobs/{ids[0]}/artifacts/1')"), c.eval(f"{image}.src")
        wait(c, f"{image}.naturalWidth > 0")
        print("  OK  画廊按下标 1 加载并解码真实 PNG")
        c.eval("""window.hideSummary=true;q('[data-shot-view="table"]').click()""")
        wait(c, f"""!!q('tr[data-sid="{first}"] .shot-jobs')""")
        assert all("状态未知" in cell(sid) and "未提交" not in cell(sid) for sid in [first, empty])
        c.eval("""q('[data-shot-view="grid"]').click()""")
        wait(c, f"""!!q('.sb-card[data-sid="{first}"]')""")
        assert c.eval("qa('.sb-card').every(s=>s.innerText.includes('状态未知')&&!s.innerText.includes('未提交'))")
        c.eval("window.hideSummary=false;q('[data-retry]').click()")
        wait(c, f"!!{image} && {image}.naturalWidth > 0")
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("  OK  摘要缺失时两种视图均明示状态未知，重试恢复")


MUTATIONS = """
writing-shot-jobs.js 强制预览下标为 0 → 画廊下标 1 的 URL 断言失败。
writing-shot-jobs.js 将状态未知改作未提交 → 读取失败断言失败。
"""

if __name__ == "__main__":
    main()
