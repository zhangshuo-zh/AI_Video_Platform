"""空库、真实目录和 FFmpeg。先确认本地匹配，再校验上传目标、丢响应复用和审核跳转。"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc

RECORDER = bc.FORM_RECORDER + r"""
window.uploads = [];
window.faults = ['disconnect', 'partial', 'empty'];
const originalFetch = window.fetch;
window.fetch = async (input, init) => {
  if (!/\/shots\/\d+\/media$/.test(new URL(input.url || input, location.href).pathname)) {
    return originalFetch(input, init);
  }
  const data = Object.fromEntries(init.body);
  data.file = data.file.name;
  uploads.push(data);
  const response = await originalFetch(input, init);
  if (response.ok && data.expected_seq === '2' && faults.length) {
    const fault = faults.shift();
    await response.text();
    if (fault === 'empty') return new Response('', {status: 201});
    if (fault === 'partial') return new Response('{"job_id":', {status: 201});
    throw new TypeError("模拟服务端已保存但客户端丢失响应");
  }
  return response;
};
window.row = name => qa('[data-bm-row]').find(r => r.querySelector('.bm-file strong').textContent === name);
window.picked = () => qa('[data-bm-pick]:checked').map(r => +r.closest('article').dataset.seq);
"""

MUTATIONS = {
    "auto": ("shot-media-plan.js", "entry.choice ?? !warnings.length", "entry.choice ?? true", "重号和偏差须确认"),
    "exclusive": ("shot-media-plan.js", "other.choice = false", "other.choice = true", "重号只能勾选一条"),
    "retry": ("views/writing-batch-media.js", "e.file, e.key,", "e.file, String(Date.now()),", "重试沿用原键"),
    "stale": ("views/writing-batch-media.js", "401, 403, 404, 409", "401, 403, 404", "调序后停止后续上传"),
}


def fixture(folder):
    folder.mkdir()
    for filename, color in [("01.mp4", "teal"), ("Shot002_v1.mp4", "salmon"),
                            ("Shot002_v2.mp4", "coral"), ("第3镜.mp4", "steelblue"),
                            ("晚风 & 远景.mp4", "indigo"), ("E02_Shot001.mp4", "pink")]:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=2",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", str(folder / filename)], check=True)
    (folder / "04.mp4").write_bytes(b"broken")
    (folder / "任务.json").write_text("{}")


def check_plan(c):
    """用不连续镜号和 1 ms 的时长差检查边界，避免用数组位置代替真实镜号。"""
    result = c.eval("""(async () => {
      const {planMedia} = await import('/js/shot-media-plan.js');
      const shot = {seq:7, duration:4, job_summary:{total:0}, trim_in_ms:0, trim_out_ms:0};
      const check = (duration, opts={}) => {
        const entry = {seq:7, path:'07.mp4', preview:{duration}, choice:null};
        const p = planMedia([{...shot, seq:2}, {...shot, ...opts}], [entry]);
        return [p.selected.length, p.missing.map(s=>s.seq), p.rows[0].warnings];
      };
      return [check(3), check(5), check(5.001), check(2.999), check(4,{trim_in_ms:4000}),
              check(4,{trim_out_ms:4001}), check(4,{trim_out_ms:4000}), check(4,{job_summary:null})];
    })()""")
    assert all(missing == [2] for _, missing, _ in result)
    assert [n for n, _, _ in result] == [1, 1, 0, 0, 0, 0, 1, 0], result
    assert "粗剪" in result[4][2][0] and "未核实" in result[7][2][0], result
    print("通过 · 非连续镜号、25% 边界、粗剪出入点及作业历史缺失", flush=True)


def check(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token), TemporaryDirectory() as tmp:
        from repositories.jobs import jobs
        folder = Path(tmp) / "初剪"
        fixture(folder)
        pid = bc.api("/api/projects", token, "POST", {"name": "落日车站"})["id"]
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "归途"})["id"]
        shots = [bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                        {"summary": name, "duration": seconds, "prompt": name})["id"]
                 for name, seconds in [("站台上亮起路灯", 2), ("脚步停在黄线外", 2),
                                       ("列车缓缓驶入车站", 5), ("拉远，看见海岸线", 2)]]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})

        def wait(expr, label):
            assert bc.wait_for(c, expr, timeout=12), (label, c.eval(
                "[q('#batch-media')?.innerText.slice(-520), window.__errs, window.uploads]"))

        def click(selector):
            wait(f"visible(q('{selector}'))", selector)
            c.eval(f"q('{selector}').click()")

        def pick(name):
            c.eval(f"row('{name}').querySelector('[data-bm-pick]').click()")

        def screen(name):
            assert c.eval("""[q('#batch-media .modal-box'), q('#bm-body'), ...qa('.bm-row')].every(b =>
              b.scrollWidth<=b.clientWidth+1 && b.getBoundingClientRect().right<=innerWidth+1) &&
              q('#bm-close').getBoundingClientRect().bottom<=innerHeight+1"""), name
            bc.capture(c, screenshots, name)

        bc.viewport(c, 1440, 960)
        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-batch-media")
        many = Path(tmp) / "多版本"
        many.mkdir()
        for n in range(12):
            (many / f"Shot2_v{n}.mp4").write_bytes((folder / "Shot002_v1.mp4").read_bytes())
        (many / "远景.mp4").write_bytes((folder / "01.mp4").read_bytes())
        bc.choose_files(c, "#bm-dir", [many])
        wait("qa('.bm-row').length===12", "多页预览")
        click('[data-bm-tab="issues"]')
        click('[data-bm-page="1"]')
        assert c.eval("document.activeElement.dataset.bmPage==='-1' && qa('.bm-row').length===1")
        click("[data-bm-map]")
        c.eval("""const target = q('[data-bm-target]'); target.value='1';
                  target.dispatchEvent(new Event('change',{bubbles:true}))""")
        assert c.eval("""document.activeElement.closest('article')===row('远景.mp4') &&
                      q('[data-bm-tab=all]').ariaPressed==='true' &&
                      row('远景.mp4').querySelector('input').checked"""), "改派后跟随原文件"
        assert c.eval("picked()") == [1], "重号和偏差须确认"
        click("#bm-close")
        click("#shot-batch-media")
        assert c.eval("!qa('.bm-row').length && !uploads.length")
        print("通过 · 13 个文件跨页改派、焦点跟随与关闭清理", flush=True)
        bc.choose_files(c, "#bm-dir", [folder])
        wait("qa('[data-bm-row]').length===7", "读目录完成")
        assert c.eval("picked()") == [1], "重号和偏差须确认"
        assert c.eval("""qa('.bm-thumb img').length===5 && q('#bm-overview').innerText.includes('忽略 1') &&
            q('#bm-overview').innerText.includes('重号 1') && row('第3镜.mp4').innerText.includes('25%') &&
            ['04.mp4','E02_Shot001.mp4'].every(n => row(n).querySelector('input').disabled &&
            !row(n).querySelector('[data-bm-map]')) && row('E02_Shot001.mp4').innerText.includes('集号')""")
        screen("batch-media")
        check_plan(c)
        bc.viewport(c, 390, 760)
        screen("batch-mobile")
        click('[data-bm-tab="missing"]')
        assert c.eval("qa('.bm-missing').length===1 && q('.bm-missing').textContent.includes('海岸线')")
        click('[data-bm-tab="issues"]')
        assert c.eval("qa('.bm-row').length===6")
        click('[data-bm-tab="all"]')
        bc.viewport(c, 1440, 960)
        click("[data-bm-play]")
        wait("q('#batch-media video')?.readyState>=2", "本机预览")
        click("#bm-close")
        click("#bm-toggle")
        assert not c.eval("picked()")
        click("#bm-toggle")
        assert c.eval("picked()") == [1]
        pick("Shot002_v1.mp4")
        assert c.eval("picked()") == [1, 2], "重号只能勾选一条"
        pick("Shot002_v2.mp4")
        assert c.eval("picked()") == [1, 2], "重号只能勾选一条"
        assert c.eval("row('Shot002_v2.mp4').querySelector('input').checked"), "重号只能勾选一条"
        pick("第3镜.mp4")
        c.eval("""row('晚风 & 远景.mp4').querySelector('[data-bm-map]').click();
          const sel = q('[data-bm-target]'); sel.value='4'; sel.dispatchEvent(new Event('change',{bubbles:true}))""")
        assert c.eval("picked()") == [1, 2, 3, 4]
        assert not jobs.ids_for_project(pid) and not c.eval("uploads")
        print("通过 · 目录、缩略图、本地回放、手机布局、错集、损坏、重号互斥、手动补缺和偏差", flush=True)

        c.eval("q('#bm-submit').click(); q('#bm-submit').click(); q('#bm-close').click()")
        wait("q('#bm-message').textContent.includes('已暂停')", "仅完成当前镜")
        assert c.eval("uploads.length===1 && qa('[data-bm-review]').length===1")
        click("#bm-submit")
        wait("visible(q('#bm-retry')) && qa('[data-bm-review]').length===3", "捕获丢失响应")
        assert len(jobs.ids_for_project(pid)) == 4
        screen("batch-retry")
        for fault in ("断线", "201 响应截断", "201 空响应"):
            wait("!q('#bm-body').inert", "等待重试")
            assert c.eval("""row('Shot002_v2.mp4').innerText.includes('结果未确认') &&
                !row('Shot002_v2.mp4').querySelector('[data-bm-map]') &&
                row('Shot002_v1.mp4').querySelector('input').disabled"""), fault + "后须锁定同镜"
            click("#bm-retry")
        wait("qa('[data-bm-review]').length===4 && q('#bm-message').textContent.includes('复用 1')", "复用已入库视频")
        uploads = c.eval("uploads")
        names = ["01.mp4", "Shot002_v2.mp4", "第3镜.mp4", "晚风 & 远景.mp4"]
        assert [u["file"] for u in uploads] == names + [names[1]] * 3, uploads
        assert [int(u["expected_seq"]) for u in uploads] == [1, 2, 3, 4, 2, 2, 2], uploads
        assert all(u["expected_episode_id"] == str(eid) and u["expected_episode_seq"] == "1"
                   and u["expected_revision"] == "1" for u in uploads)
        assert all(u["request_key"] == uploads[1]["request_key"] for u in uploads[4:]), "重试沿用原键"
        ids = c.eval("qa('[data-bm-review]').map(b=>+b.dataset.bmReview)")
        assert set(ids) == set(jobs.ids_for_project(pid))
        for jid, sid, name in zip(ids, shots, names, strict=True):
            job = jobs.get(jid)
            params = json.loads(job["params_json"])
            assert job["shot_id"] == sid and params["filename"] == name
            assert params["sha256"] == hashlib.sha256((folder / name).read_bytes()).hexdigest()
            assert not bc.api(f"/api/jobs/{jid}/review", token)["signatures"]
        click(f'[data-bm-review="{ids[1]}"]')
        wait(f"q('#sw-review-target')?.dataset.reviewJob==='{ids[1]}'", "直达复用版本")
        assert c.eval("q('#sw-review-version').selectedOptions[0].textContent.includes('Shot002_v2.mp4')")
        assert c.eval("""qa('.sd-track img').length===4 &&
          qa('.sd-track img').every(img=>img.src.startsWith('data:image/jpeg;base64,')) &&
          !q('.sd-track video')"""), "选镜带应只复用本批已导入中间帧"
        click("[data-panel=preview]")
        assert c.eval("!!q('#sw-panel-preview .sd-rail') && qa('.sd-rail').length===1")
        click("[data-panel=review]")
        assert c.eval("!!q('#sw-panel-review .sd-rail') && qa('.sd-rail').length===1")
        print("通过 · 暂停、重入保护、丢失响应、仅重试失败、四镜回读文件哈希与审核版本", flush=True)

        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-batch-media")
        bc.choose_files(c, "#bm-files", [folder / n for n in names[:2]])
        wait("qa('.bm-row').length===2", "多选已有视频")
        assert c.eval("!picked().length && qa('.bm-row').every(r=>r.innerText.includes('已有视频作业'))")
        for name in names[:2]:
            pick(name)
        bc.api(f"/api/episodes/{eid}/shots/reorder", token, "PUT",
               {"shot_ids": shots[::-1], "expected_shot_ids": shots})
        count = c.eval("uploads.length")
        click("#bm-submit")
        wait("!q('#bm-body').inert", "等待调序后响应")
        assert c.eval(f"uploads.length==={count + 1} && q('#bm-submit').hidden"), "调序后停止后续上传"
        assert set(jobs.ids_for_project(pid)) == set(ids)
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("通过 · 已有作业默认不选、预览后调序拦截整条剩余队列", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not args.mutation:
        check(screenshots=args.screenshots)
    else:
        module, original, change, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend(f"js/{module}", original, change) as copy:
            try:
                check(frontend=copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
