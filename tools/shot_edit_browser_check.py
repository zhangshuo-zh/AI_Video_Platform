"""空库、真实 HTTP 与 Chrome 验收分镜写入、冲突和截帧交接。仅使用 FFmpeg 色片。"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import production_browser_check as bc

mc = bc.mc
# 记录写请求和整集分镜查询，不修改请求或响应。通过接口回读独立判断实际保存结果。
RECORDER = r"""
window.q = s => document.querySelector(s);
window.writes = [];
window.episodeReads = [];
const send = window.fetch;
window.fetch = async (url, opts) => {
  const target = new URL(url.url || url, location.href);
  if ((opts?.method || url.method || 'GET') === 'GET' && /^\/api\/episodes\/\d+\/shots$/.test(target.pathname))
    episodeReads.push(target.pathname + target.search);
  const res = await send(url, opts);
  if (/\/api\/shots\/\d+(\/extract-frame)?$/.test(url) && ['PUT','PATCH','POST'].includes(opts?.method))
    writes.push({url:String(url), method:opts.method, body:JSON.parse(opts.body), status:res.status});
  return res;
};
"""


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="验收·分镜写入", description="", tags=[])
    eid = post(f"/api/projects/{pid}/episodes", title="第一集")
    asset = post(f"/api/projects/{pid}/assets", kind="character", name="冬梨")
    url = f"/api/episodes/{eid}/shots"
    first = post(url, summary="起风\n回首", prompt="落日\n树影", duration=1.2, style="平涂",
                 shot_size="全景", aspect="16:9", negative_prompt="错字\n水印",
                 first_frame_image="a.png", last_frame_image="b.png")
    second = post(url, summary="第二镜")
    third = post(url, summary="第三镜")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return pid, eid, asset, first, second, third


def check_edits(c, token, data):
    _, eid, asset, first, second, third = data

    def rows():
        return bc.api(f"/api/episodes/{eid}/shots", token)

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8), (expr, c.eval("[writes,window.__errs]"))

    def refresh_after(action, selector):
        c.eval(f"window.old=q('{selector}');" + action)
        wait(f"!old.isConnected && !!q('{selector}')")

    mc.go(c, mc.BASE + "/#writing/2")
    wait("!!q('#shot-pick-all')")
    for suffix, key, expected in [
        ("apply-style", "style", "水墨"),
        ("add-asset", "asset_ids", [asset]),
        ("merge-spec", "prompt", "落日\n树影；景别：全景；风格：水墨"),
    ]:
        before = rows()[0]
        refresh_after(f"""q('[data-pick-shot="{first}"]').click();
          q('#shot-batch-style').value='水墨';q('#shot-batch-asset').value='{asset}';
          q('#shot-batch-{suffix}').click()""", "#shot-pick-all")
        after = rows()[0]
        assert after[key] == expected, after
        for field in ("aspect", "negative_prompt", "first_frame_image", "last_frame_image", "summary",
                      "style", "prompt", "asset_ids", "shot_size", "duration", "reference_requirements"):
            if field != key:
                assert after[field] == before[field], (suffix, field, after)
        assert c.eval("writes.at(-1).body") == {key: expected, "expected_revision": before["revision"]}
        assert after["revision"] == before["revision"] + 1
        print(f"通过 · {suffix} 仅改 {key}", flush=True)

    # 第一镜已绑定，第二镜版本冲突，第三镜仍应成功。重试不得再发第一、第三镜。
    bc.api(f"/api/shots/{second}", token, "PATCH", {"style": "已更新", "expected_revision": rows()[1]["revision"]})
    refresh_after(f"""writes.length=0;q('#shot-pick-all').click();
      q('#shot-batch-asset').value='{asset}';q('#shot-batch-add-asset').click()""", "#shot-pick-all")
    assert c.eval("writes.map(w=>w.status)") == [409, 200]
    assert c.eval("[...document.querySelectorAll('.shot-pick:checked')].map(e=>+e.dataset.pickShot)") == [second]
    assert c.eval("q('#shot-batch-report').textContent.includes('第 2 镜') && +q('#shot-batch-asset').value") == asset
    refresh_after("q('#shot-batch-add-asset').click()", "#shot-pick-all")
    assert len(c.eval("writes")) == 3 and c.eval("writes.at(-1).url").endswith(f"/shots/{second}")
    assert c.eval("writes[1].url").endswith(f"/shots/{third}")
    assert [row["asset_ids"] for row in rows()] == [[asset]] * 3
    assert rows()[1]["style"] == "已更新" and not c.eval("!!q('.shot-pick:checked')")
    print("通过 · 跳过未变项、冲突后继续、仅重试失败镜头", flush=True)

    # 等待形态读取完成后再保存，防止慢机器上点到仍在加载的表单。
    def edit_shot(sid):
        c.eval(f"""q('[data-edit-shot="{sid}"]').click()""")
        wait("!!q('#sm-reference-fields [data-reference-asset]')")

    edit_shot(first)
    refresh_after("""const usage=q('#sm-reference-fields textarea');usage.value='正面';
      usage.dispatchEvent(new Event('input',{bubbles:true}));q('#sm-save').click()""", "#shot-pick-all")
    usage = [{"asset_id": asset, "variant_id": None, "purpose": "正面"}]
    assert rows()[0]["reference_requirements"] == usage
    assert set(c.eval("writes.at(-1).body")) == {"expected_revision", "reference_requirements"}
    edit_shot(first)
    refresh_after("q('#sm-summary').value='回头';q('#sm-save').click()", "#shot-pick-all")
    assert set(c.eval("writes.at(-1).body")) == {"expected_revision", "summary"}
    assert rows()[0]["summary"] == "回头" and rows()[0]["reference_requirements"] == usage
    print("通过 · 单镜弹窗保存用途，单改摘要不重写用途", flush=True)
    edit_shot(second)
    c.eval("q('#sm-summary').value='未保存的摘要'")
    bc.api(f"/api/shots/{second}", token, "PATCH", {"expected_revision": rows()[1]["revision"],
                                                 "first_frame_image": "new<&>.png"})
    c.eval("q('#sm-save').click()")
    wait("writes.at(-1)?.status===409 && !!q('#sm-error')?.textContent")
    assert c.eval("!q('#shot-modal').hidden && q('#sm-summary').value") == "未保存的摘要"
    assert rows()[1]["first_frame_image"] == "new<&>.png" and rows()[1]["summary"] == "第二镜"
    print("通过 · 旧单镜弹窗保留草稿，拒绝覆盖首帧", flush=True)

    mc.go(c, mc.BASE + f"/#shot/0/a{first}")
    wait("!!q('#sw-edit')")
    refresh_after("""performance.clearResourceTimings();q('#sw-edit').click();q('#sw-size').value='特写';
        q('#sw-save').click()""", "#sw-edit")
    assert set(c.eval("writes.at(-1).body")) == {"shot_size", "expected_revision"}
    assert rows()[0]["shot_size"] == "特写" and rows()[0]["negative_prompt"] == "错字\n水印"
    assert not c.eval(f"performance.getEntriesByType('resource').some(r=>r.name.endsWith('/episodes/{eid}/shots'))")
    c.eval("q('.sw-other-sections summary').click()")
    assert c.eval("q('[data-clear-frame]').offsetWidth>0")
    refresh_after("""q('[data-clear-frame="first_frame_image"]').click()""", "#sw-edit")
    assert rows()[0]["first_frame_image"] == "" and rows()[0]["last_frame_image"] == "b.png"
    refresh_after("q('#sw-trim-out-num').value='250';q('#sw-trim-save').click()", "#sw-edit")
    assert rows()[0]["trim_out_ms"] == 250 and set(c.eval("writes.at(-1).body")) == {"trim_out_ms", "expected_revision"}
    print("通过 · 工作台保留多行文案，明确清槽，独立保存粗剪，无整集回读", flush=True)

    assert c.eval("q('[data-open-refs]').offsetWidth>0")
    c.eval("q('[data-open-refs]').click()")
    wait("!!q('[data-swr-asset]') && !q('#swr-save').disabled")
    refresh_after(f"""q('[data-swr-asset="{asset}"]').click();q('#swr-save').click()""", "#sw-edit")
    assert rows()[0]["asset_ids"] == [] and not rows()[0]["reference_requirements"]
    assert set(c.eval("writes.at(-1).body")) == {"asset_ids", "expected_revision"}
    print("通过 · 工作台清空引用只改资产列表", flush=True)
    rows_before_conflict = rows()[0]
    c.eval("q('#sw-edit').click();q('#sw-prompt').value='本地草稿'")
    bc.api(f"/api/shots/{first}", token, "PATCH", {"expected_revision": rows()[0]["revision"], "prompt": "新版"})
    c.eval("q('#sw-save').click()")
    wait("writes.at(-1)?.status===409 && !!q('#sw-error')?.textContent")
    assert c.eval("!q('#sw-modal').hidden && q('#sw-prompt').value") == "本地草稿"
    assert rows()[0]["prompt"] == "新版"
    c.eval("""q('[data-close="sw-modal"]').click()""")
    wait("q('#sw-modal').hidden")
    c.eval("q('#sw-edit').click()")
    assert c.eval("q('#sw-prompt').value") == rows_before_conflict["prompt"]
    assert not c.eval("window.__errs")
    assert c.eval("episodeReads") == [], ("工作台挂载、编辑或清槽回读整集", c.eval("episodeReads"))
    print("通过 · 工作台拒绝旧版本，保留本地草稿，整集查询 0 次", flush=True)


def check_frames(c, token, data):
    from tests.test_m3_features import _make_approved_video

    pid, eid, _, first, second, _ = data
    uid = mc._admin_id()
    red = _make_approved_video(pid, eid, first, uid, "green", second_color="red")["id"]
    blue = _make_approved_video(pid, eid, first, uid, "blue")["id"]
    bc.api(f"/api/jobs/{blue}/review-sign", token, "POST",
           {"anchor": "artifact", "decision": "returned", "note": "退回蓝片"})

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=10), (expr, c.eval("[writes,window.__errs]"))

    def target():
        return bc.api(f"/api/shots/{second}/workbench", token)["setting"]

    def rgb(path):
        png = Path(os.environ["FASTVIDEO_FILES"]) / path
        return list(subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", str(png), "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ]))

    mc.go(c, mc.BASE + f"/#shot/0/a{first}")
    wait("!!q('#sw-extract-tail')")
    assert c.eval("+q('[data-frame-capture=stage]').dataset.frameJob") == red
    before = target()
    c.eval("q('#sw-extract-tail').click()")
    wait("!!q('[data-d-ok]')")
    assert "new<&>.png" in c.eval("q('[data-d-body]').textContent")
    c.eval("q('[data-d-cancel]').click()")
    assert target() == before and c.eval("writes.length") == 0
    for point, channel in [("last", 0), ("trim", 1)]:
        c.eval(f"""window.old=q('#sw-extract-tail');q('#sw-tail-point').value='{point}';
          old.click();q('[data-d-ok]').click()""")
        wait("!old.isConnected && !!q('#sw-extract-tail')")
        after = target()
        # 截帧改写下一镜后，选镜条必须展示新文件，旧图、错位和仅有 URL 均不算通过。
        selector = f'.sd-track [data-jump="{second}"] img[alt="首帧参考"]'
        wait(f"""(() => {{
          const img = q('{selector}');
          return !!img && img.complete && img.naturalWidth > 0;
        }})()""")
        assert c.eval(f"q('{selector}').getAttribute('src')") == f"/files/{after['first_frame_image']}?thumb=true"
        assert c.eval("episodeReads") == [], ("截帧交接回读整集", c.eval("episodeReads"))
        color = rgb(after["first_frame_image"])
        assert color[channel] > 100 and sum(color) - color[channel] < 10, (point, color)
        body = c.eval("writes.at(-1).body")
        assert body["job_id"] == red and body["artifact_index"] == 0 and body["expected_artifact_version"]
        assert body["expected_next_shot_id"] == second and body["expected_next_revision"] == before["revision"]
        assert after["revision"] == before["revision"] + 1
        assert (body.get("offset_ms") == 250 if point == "trim" else body.get("position") == "last")
        print(f"通过 · {point} 取正式作业 #{red}，像素 {color}，排除退回版 #{blue}", flush=True)
        before = after

    c.eval("q('[data-panel=review]').click()")
    assert c.eval("q('[data-frame-capture=review] button[id^=sw-extract-current]').offsetWidth>0")
    c.eval("q('[data-frame-capture=review] button[id^=sw-extract-current]').click()")
    wait("!!q('[data-frame-capture=review] a[download]:not([hidden])')?.href")
    assert c.eval("writes.at(-1).body.job_id") == blue
    assert rgb(c.eval("q('[data-frame-capture=review] a[download]').pathname").removeprefix("/files/"))[2] > 240
    assert target() == before and not c.eval("window.__errs")
    print("通过 · 审核播放器仅下载当前蓝帧，未改下一镜", flush=True)
    c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
    for panel, selector in (("review", "[data-frame-capture=review]"), ("preview", "#sw-trim-scrubber")):
        layout = c.eval(f"""(() => {{
          q('[data-panel={panel}]').click();
          const el = q('{selector}');
          return [el.clientWidth,el.scrollWidth-el.clientWidth,Math.round(el.getBoundingClientRect().right)];
        }})()""")
        assert layout[0] > 0 and layout[1] <= 1 and layout[2] <= 390, layout
    print("通过 · 390px 下正式和审核播放器的截帧控件都可见", flush=True)


def main():
    os.environ["FASTVIDEO_FFMPEG"] = "ffmpeg"
    with bc.isolated_browser(RECORDER) as (c, token):
        data = seed(token)
        check_edits(c, token, data)
        check_frames(c, token, data)


if __name__ == "__main__":
    main()
