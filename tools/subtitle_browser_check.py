"""空库 Chrome 验收字幕生成、直接下载、切集与烧录选项，模型和合成不派单。"""
from __future__ import annotations

import argparse
import tempfile
import time
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "fill": ("api.generateAutoSubtitles(projectId, episodeId, fillMissing)",
             "api.generateAutoSubtitles(projectId, episodeId, true)", "默认 SRT 只保留台词和旁白"),
    "burn": ("state?.subtitle_supported ? wrap.querySelector('#cp-sub')?.value || null : null",
             "wrap.querySelector('[data-sub-selection]')?.value || null", "无滤镜时不提交字幕路径"),
    "late": ("const next = await action();\n        if (!active(ticket)) return;",
             "const next = await action();", "迟到结果不可跨集选中"),
}


def check(c, token, downloads: Path):
    from repositories.content import shots
    from tests.test_m3_features import _write_test_png

    def wait(expression, note):
        assert bc.wait_for(c, f"!!({expression})"), (note, c.eval(
            "[location.hash, window.__errs, q('#cp-modal-err')?.textContent,q('#cp-srt-wrap')?.innerText]"))
        print("通过 ·", note, flush=True)

    pid = bc.api("/api/projects", token, "POST", {"name": "字幕导出"})["id"]
    project = f"/api/projects/{pid}"
    ep = bc.api(f"{project}/episodes", token, "POST", {"title": "对话"})["id"]
    silent = bc.api(f"{project}/episodes", token, "POST", {"title": "空镜"})["id"]
    bc.api(f"/api/episodes/{silent}/shots", token, "POST", {"summary": "晨雾散去"})
    first = bc.api(f"/api/episodes/{ep}/shots", token, "POST", {"summary": "开场空镜", "duration": 2})
    shot = bc.api(f"/api/episodes/{ep}/shots", token, "POST", {"summary": "两人碰面", "duration": 3})
    frame = f"shots/{pid}/subtitle-preview.png"
    _write_test_png(bc.mc.TMP / "files" / frame)
    for row in (first, shot):
        shots.set_frame_image(row["id"], first_frame_image=frame)
    for kind, text in [("dialogue", "你来了。"), ("narration", "雨停了。"), ("dialogue", "走吧。")]:
        bc.api(f"{project}/audio-clips", token, "POST", {
            "kind": kind, "episode_id": ep, "shot_id": shot["id"], "text": text})
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": ep})

    c.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(downloads))
    c.cmd("Page.navigate", url=f"{bc.BASE}/#composition")
    wait("window.q && q('[data-new-comp]')", "进入成片中心")
    # 字幕读写、静帧预演预检和下载走真实路由。模拟滤镜可用时仅跳过本机缺失的烧录能力，
    # 截住最后的合成请求，核对实际发送的字幕路径。
    c.eval("""(async () => {
      const {api} = await import('/js/api.js');
      window.burn = false;
      for (const key of ['compositionSubtitles','generateAutoSubtitles']) {
        const real=api[key];
        api[key]=async(...args)=>({...await real(...args), subtitle_supported:burn});
      }
      const precheck=api.compositionPrecheck;
      api.compositionPrecheck=async(pid,ep,path,mode)=>{
        const result=await precheck(pid,ep,path,mode);
        if(burn && path && result.items.some(item=>item.code==='subtitle.filter' && item.level==='阻塞'))
          return precheck(pid,ep,null,mode);
        return result;
      };
      // 模拟明确的入队前拒绝。无状态码的异常会进入丢失回执恢复流程并关闭弹窗。
      api.createComposition=async(pid,params)=>{
        window.probe=params;
        throw Object.assign(new Error('仅验请求参数'), {status:422});
      };
      window.submitProbe=()=>{
        window.probe=null;
        q('[data-cp-ok]').click();
      };
      window.switchEpisode=id=>{
        q('#cp-ep').value=String(id); q('#cp-ep').dispatchEvent(new Event('change'));
      };
      q('[data-new-comp]').click();
      q('#cp-mode').value='animatic';
      q('#cp-mode').dispatchEvent(new Event('change'));
    })()""")
    wait("q('#cp-sub-auto') && !q('#cp-sub-fill').checked && q('#cp-sub').disabled", "无字幕滤镜也可生成")
    c.eval("q('#cp-sub-auto').click(); q('#cp-sub-auto').click()")
    wait("q('#cp-sub-download')?.innerText==='下载 SRT'", "生成后直接提供下载")
    c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
    wait("""q('#cp-sub-library').selectedOptions[0]?.textContent.includes('台词与旁白')
         && q('#cp-srt-wrap').scrollWidth <= q('#cp-srt-wrap').clientWidth + 1
         && q('#cp-sub-download').getBoundingClientRect().right <= innerWidth""", "窄屏可见字幕来源和下载按钮")
    c.cmd("Emulation.clearDeviceMetricsOverride")
    assert len(bc.api(f"{project}/composition-subtitles", token)["items"]) == 1
    c.eval("q('#cp-sub-download').click()")
    for _ in range(80):
        if list(downloads.glob("*.srt")):
            break
        time.sleep(.1)
    result, = downloads.glob("*.srt")
    assert result.read_text(encoding="utf-8") == (
        "1\n00:00:02,000 --> 00:00:05,000\n你来了。\n雨停了。\n走吧。\n"), "默认 SRT 只保留台词和旁白"
    wait("q('#cp-pre .chip.amber') && q('#cp-pre').innerText.includes('静帧')", "静帧预演检查完成")
    c.eval("submitProbe()")
    wait("window.probe && !q('[data-cp-ok]').disabled && q('#cp-sub-auto').getClientRects().length"
         " && q('#cp-modal-err').textContent==='仅验请求参数'", "检查无滤镜合成请求")
    assert c.eval("probe.subtitle_path === null"), "无滤镜时不提交字幕路径"
    c.eval("q('#cp-sub-fill').click();q('#cp-sub-auto').click()")
    wait("q('#cp-sub-library')?.options.length===3 && !q('#cp-srt-wrap').inert", "主动补入空镜描述")
    assert c.eval("fetch(q('#cp-sub-download').href).then(r=>r.text()).then(t=>t.includes('开场空镜'))")
    c.eval(f"switchEpisode({silent})")
    wait("q('#cp-sub-auto') && !q('#cp-sub-download') && !q('#cp-sub-fill').checked", "切集清空上一集的选择")
    c.eval("q('#cp-sub-auto').click()")
    wait("!q('#cp-modal-err').hidden && q('#cp-modal-err').innerText.includes('补分镜描述')", "无台词时给出下一步")
    c.eval(f"burn=true; switchEpisode({ep})")
    wait("q('#cp-sub-auto') && !q('#cp-sub').disabled && !q('#cp-sub').value", "能烧录的机器默认不选旧字幕")
    c.eval("q('#cp-sub-auto').click()")
    wait("q('#cp-sub-download') && !!q('#cp-sub').value", "自动选中刚生成的字幕")
    wait("q('#cp-pre .chip.amber') && q('#cp-pre').innerText.includes('静帧')", "静帧预演检查完成")
    c.eval("submitProbe()")
    wait("window.probe?.subtitle_path===q('#cp-sub').value && !q('[data-cp-ok]').disabled", "仅有滤镜时提交选中字幕")
    c.eval("q('[data-cp-sub-del]').click()")
    wait("!q('#cp-sub-download') && !q('#cp-sub').value", "删除后不再引用旧字幕")
    c.eval("""(async()=>{
      const {api}=await import('/js/api.js');
      const real=api.generateAutoSubtitles;
      api.generateAutoSubtitles=async(...args)=>{
        const generated=await real(...args);
        await new Promise(resolve=>window.finish=resolve);
        return generated;
      };
      q('#cp-sub-auto').click();
    })()""")
    wait("typeof window.finish==='function'", "延后一次真实生成的回包")
    c.eval(f"switchEpisode({silent})")
    wait("q('#cp-sub-auto') && !q('#cp-srt-wrap').inert", "切集不等待上一集字幕结果")
    c.eval("window.finish();new Promise(r=>setTimeout(r,0))")
    assert c.eval("!q('#cp-sub-download') && !q('#cp-sub').value"), "迟到结果不可跨集选中"
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def main(frontend=None):
    with (
        tempfile.TemporaryDirectory(prefix="fv-srt-download-") as tmp,
        bc.isolated_browser("window.q=s=>document.querySelector(s)", frontend=frontend) as (c, token),
    ):
        check(c, token, Path(tmp))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=list(MUTATIONS))
    args = parser.parse_args()
    if args.mutation:
        old, new, reason = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/views/composition-subtitles.js", old, new) as copy:
            try:
                main(copy)
            except AssertionError as error:
                assert reason in str(error), error
                print("已拦截 ·", reason)
            else:
                raise AssertionError("未被拦截 " + reason)
    else:
        main()
