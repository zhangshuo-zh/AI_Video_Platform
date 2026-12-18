"""真实镜头工作台、项目风格、签字与复制文案。临时库和 FFmpeg 色片，剪贴板只写页面内存。"""
from __future__ import annotations

import json
import os

import production_browser_check as bc

mc = bc.mc
RECORDER = r"""
window.q = s => document.querySelector(s);
window.copies = [];
Object.defineProperty(navigator, 'clipboard', {value: {async writeText(text) {
  if (window.denyCopy) throw new DOMException('denied', 'NotAllowedError');
  copies.push(text);
}}});
"""


def seed(token, style):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name=f"工作台 · {style}", art_style=style)
    eid = post(f"/api/projects/{pid}/episodes", title="第一集")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    shots_url = f"/api/episodes/{eid}/shots"
    if style == "2d":
        aid = post(f"/api/projects/{pid}/assets", kind="character", name="阿昭", consistency_prompt="银色发簪")
        vid = post(f"/api/assets/{aid}/variants", variant_type="outfit", name="夜行", prompt="窄袖青衣")
        explicit = post(shots_url, summary="回首", prompt="目光停留在远山", duration=3, style="3D",
                        aspect="16:9", negative_prompt="水印", asset_ids=[aid], variant_ids=[vid])
        return pid, eid, explicit, post(shots_url, summary="云层翻动")
    aid = post(f"/api/projects/{pid}/assets", kind="scene", name="竹林", consistency_prompt="山间浅雾")
    return pid, eid, post(shots_url, summary="日出", asset_ids=[aid])


def open_shot(c, sid):
    mc.go(c, f"{mc.BASE}/#shot/0/a{sid}")
    assert bc.wait_for(c, "!!q('#sw-copy-video-prompt')"), c.eval("window.__errs")


def preview(c):
    c.eval("q('#sw-copy-video-prompt').click()")
    assert bc.wait_for(c, "!!q('#sw-prompt-modal:not([hidden]) #sw-prompt-preview')", 2), "复制前缺少文本预览"
    assert c.eval("copies.length") == 0, "打开预览时擅自改写了剪贴板"
    return c.eval("q('#sw-prompt-preview').value")


def reviewed_job(pid, eid, sid):
    """索引 0 是元数据，实际视频在索引 1。先前版本的签字必须降为历史。"""
    import jobfiles
    import services
    from db import get_conn
    from repositories.jobs import jobs
    from repositories.reviews import reviews
    from tests.test_m3_features import _make_approved_video

    uid = mc._admin_id()
    job = _make_approved_video(pid, eid, sid, uid, "blue")
    video = jobfiles.artifact_at(job["result_paths_json"], 0)
    metadata = video.with_suffix(".json")
    metadata.write_text("{}")
    raw = json.dumps([jobfiles.relative(metadata), jobfiles.relative(video)])
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json = ? WHERE id = ?", (raw, job["id"]))
    reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job["id"], gate_id=None,
                        base_version=services.artifact_version(jobs.get(job["id"])), anchor="artifact:1",
                        decision="approved", note="已核对当版", user_id=uid)
    return job["id"], video


def check_context(c, token):
    pid, eid, sid, empty = seed(token, "2d")
    job_id, video = reviewed_job(pid, eid, sid)
    open_shot(c, sid)
    text = preview(c)
    assert all(word in text for word in ("阿昭", "银色发簪", "夜行", "窄袖青衣", "目光停留在远山",
                                          "16:9", "3 秒", "水印")), ("镜头引用或规格缺失", text)
    assert "3D" in text and "2D" not in text, ("显式镜头风格没有覆盖项目风格", text)
    assert "已附" not in text and "仅复制文字" in c.eval("q('#sw-prompt-modal').innerText")
    c.eval("q('#sw-confirm-copy').click()")
    assert bc.wait_for(c, "copies.length === 1") and c.eval("copies[0]") == text
    print("通过 · 镜头 3D 优先于项目 2D，角色与所选形态齐全，确认复制与预览逐字相同")
    assert c.eval("q('#sw-stage-player')?.src").endswith(f"/api/jobs/{job_id}/artifacts/1")
    assert c.eval("q('#sw-compose-status').textContent.trim()==='可合成'")
    assert c.eval("q('#sw-generate-status').textContent.trim()==='暂不可生成'")
    assert "历史版本" in c.eval("q('#sw-review-history').textContent")
    print("通过 · 当版签字和历史分开，索引 1 可预览，缺生成模型不阻塞合成")
    with video.open("ab") as stream:
        stream.write(b"changed")
    open_shot(c, sid)
    assert c.eval("!q('#sw-stage-player') && !!q('#sw-review-target video')")
    assert c.eval("q('#sw-compose-status').textContent.trim()==='暂不可合成'")
    assert c.eval("q('#sw-review-history').textContent.includes('已核对当版')")
    assert not c.eval("window.__errs")
    print("通过 · 文件变化后正式预览撤下，旧签字保留在历史，实际视频转回审核")
    open_shot(c, empty)
    text = preview(c)
    assert "2D" in text and all(x not in text for x in ("阿昭", "角色", "场景", "形态", "一致性")), text
    c.eval("window.denyCopy=true; q('#sw-confirm-copy').click()")
    assert bc.wait_for(c, "q('#sw-copy-result').textContent.includes('手动')")
    assert c.eval("""(() => { const box=q('#sw-prompt-preview');
      return document.activeElement===box && box.selectionStart===0 && box.selectionEnd===box.value.length
        && !copies.length && !q('#sw-prompt-modal').hidden; })()"""), "复制失败未保留手动选择"
    assert not c.eval("window.__errs")
    print("通过 · 无引用只用项目 2D，剪贴板不可用时自动选中全部文字")
    _, _, scene = seed(token, "25d")
    open_shot(c, scene)
    c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
    text = preview(c)
    assert all(x in text for x in ("2.5D", "竹林", "山间浅雾", "场景")) and "角色" not in text, text
    assert c.eval("""['#sw-prompt-preview', '#sw-confirm-copy'].every(s=>{
      const r=q(s).getBoundingClientRect(); return r.width>0 && r.left>=0 && r.right<=innerWidth;
    })"""), "窄屏下复制控件溢出"
    assert not c.eval("window.__errs")
    print("通过 · 仅场景使用项目 2.5D，390px 窄屏可读可复制")
    _, _, cg = seed(token, "3d")
    open_shot(c, cg)
    text = preview(c)
    assert "3D" in text and "2D" not in text and "2.5D" not in text, text
    assert not c.eval("window.__errs")
    print("通过 · 项目 3D 默认风格不混入其他风格")


MUTATIONS = {
    "忽略 refs.variants": "镜头引用或规格缺失",
    "优先项目风格": "显式镜头风格没有覆盖项目风格",
    "复制失败不选中文字": "复制失败未保留手动选择",
}


if __name__ == "__main__":
    os.environ["FASTVIDEO_FFMPEG"] = "ffmpeg"
    with bc.isolated_browser(RECORDER) as (cdp, session):
        check_context(cdp, session)
