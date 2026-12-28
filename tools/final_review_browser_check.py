"""空库与真实 FFmpeg，检查普通成片自动跟踪、清单保留播放器、当版签字和工程包返回。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import production_browser_check as bc

RECORDER = bc.SIGN_RECORDER + """
window.click = s => q(s).click();
window.change = (s,value) => { q(s).value=value; q(s).dispatchEvent(new Event('change')); };
"""
MUTATIONS = {
    "seek": ("composition-review.js", "time:player.currentTime", "time:0", "成片送审保留播放位置"),
    "episode": ("views/composition.js", "e.id === store.currentEpisodeId", "false", "默认跟随当前集"),
    "version": ("views/review.js", "base_version: rev.base_version", "base_version: ''", "签字绑定预览版本"),
    "return": ("composition-review.js", "param: comp.id", "param: comp.id + 1", "回到原成片版本"),
    "player": ("views/review.js", "checks.innerHTML = checklist(cl);", "refresh();", "清单保留播放器"),
}


def seed(token):
    from tests.test_m3_features import _make_approved_video

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    pid = create("/api/projects", name="验收 · 成片审核")
    first = create(f"/api/projects/{pid}/episodes", title="空白集")
    eid = create(f"/api/projects/{pid}/episodes", title="雨歇")
    sid = create(f"/api/episodes/{eid}/shots", summary="靠窗", duration=2.5)
    _make_approved_video(pid, eid, sid, bc.mc._admin_id(), "teal", seconds=2.5, second_color="yellow")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return pid, first, eid


def check(c, token, out=None):
    import worker

    def wait(condition, description, timeout=7):
        assert bc.wait_for(c, f"Boolean({condition})", timeout) is True, (description, c.eval("""[location.hash,
            q('#cp-modal-err')?.innerText,q('#cp-detail-host')?.innerText.slice(0,120),
            q('#job-review-detail')?.innerText.slice(0,120),window.__errs]"""))
        print("通过 ·", description, flush=True)

    def click(selector):
        c.eval(f"click({json.dumps(selector)})")

    def screen(name):
        if out:
            if name == "approved":
                c.eval("""(async()=>{const v=q('#job-review-detail video'); v.muted=true;
                  await v.play();await new Promise(r=>setTimeout(r,350));v.pause();})()""")
            bc.capture(c, out, name, 500)

    def size(width, height=900):
        bc.viewport(c, width, height)

    pid, first, eid = seed(token)
    size(1440)
    bc.mc.go(c, bc.BASE + "/#composition")
    wait("!!q('[data-new-comp]')", "首个成片入口")
    click("[data-new-comp]")
    wait("!q('#cp-pre').innerText.includes('正在检查')", "读取成片检查")
    assert c.eval("Number(q('#cp-ep').value)") == eid, "默认跟随当前集"
    assert c.eval("q('#cp-res').value === 'auto' && q('#cp-pre').innerText.includes('640×360')")
    # 模拟来回切集，较慢的空集结果不得覆盖已选中的这一集。
    c.eval(f"""(() => {{
        const native=window.fetch;
        window.fetch=async(input,init)=>{{
          const r=await native(input,init);
          if(String(input).includes('composition-precheck') && String(input).includes('episode_id={first}')) {{
            await new Promise(resolve=>window.resumeOld=resolve); window.oldReleased=true;
          }}
          return r;
        }};
        change('#cp-ep',{first});change('#cp-ep',{eid});
    }})()""")
    wait("!!window.resumeOld && q('#cp-pre').innerText.includes('640×360')", "先得到当前集的预检")
    c.eval("resumeOld()")
    wait("window.oldReleased && q('#cp-pre').innerText.includes('640×360')", "迟到的空集结果未覆盖")
    screen("compose")
    size(390, 680)
    wait("""[q('#cp-modal .modal-box'),q('#cp-modal .modal-body')].every(e=>e.scrollWidth-e.clientWidth<=1)
         && q('#cp-modal-title').getBoundingClientRect().top>=0
         && q('[data-cp-ok]').getBoundingClientRect().bottom<=innerHeight""",
         "390 像素可操作新建成片")
    screen("compose-mobile")
    size(1440)
    click("[data-cp-ok]")
    wait("!!q('.cp-detail[data-status=queued]') && !q('#cp-detail-host [data-review-composition]')", "排队详情不误报成功")
    uri = f"/api/projects/{pid}/compositions"
    selected, = bc.api(uri, token)
    cid, jid = selected["id"], selected["job_id"]
    assert selected["episode_id"] == eid and selected["params"]["width"] == 640
    assert worker.run_once("final-review") == jid
    wait(f"""!!q('[data-review-composition="{jid}"]') && q('.cp-video')?.readyState>=2
        && !q('[data-go-foley-review]')""", "普通成片无需刷新直接送审", timeout=12)
    c.eval("q('.cp-video').currentTime=0.6")
    wait("!q('.cp-video').seeking && Math.abs(q('.cp-video').currentTime-0.6)<0.04", "成片定位")
    screen("preview")
    c.eval("""(() => {
        const fetchOk=window.fetch;
        window.fetch=(input,init)=>{
            if(new URL(input.url||input, location.href).pathname.endsWith('/compositions') && (init?.method||'GET')==='GET'){
                window.fetch=fetchOk;
                return Promise.resolve(new Response('{}',{status:503}));
            }
            return fetchOk(input,init);
        };
    })()""")
    click(f'[data-review-composition="{jid}"]')
    wait("visible(q('[data-rq-retry]')) && !q('[data-return-composition]')", "成片来源异常可重试")
    click('[data-rq-retry]')
    wait(f"""location.hash==='#review/1/a{jid}' && q('#job-review-detail video')?.readyState>=2
        && !!q('[data-return-composition="{cid}"]')""", "成片对应的审核播放器就绪")
    wait("Math.abs(q('#job-review-detail video').currentTime-0.6)<0.04", "成片送审保留播放位置")
    assert c.eval("q('#job-review-detail .cr-head').innerText.includes('待审核') && !q('[data-export-composition]')")
    wait("q('#job-review-detail .cr-head').getBoundingClientRect().top >= q('.topbar').getBoundingClientRect().bottom",
         "页头不遮挡成片版本和审核状态")
    note = """q('#job-review-note').value='雨歇，第二集第一版';
        q('#job-review-note').dispatchEvent(new Event('input'))"""
    c.eval("window.player=q('#job-review-detail video');player.currentTime=1.1;" + note)
    approve = '[data-jsign=approved][data-anchor=artifact]'
    assert c.eval(f"q('{approve}').disabled")
    screen("review")
    size(390)
    wait("""[q('#view-root'),q('#job-review-detail'),q('.cr-layout')].every(e=>e.scrollWidth-e.clientWidth<=1)""",
         "390 像素验收界面无横向溢出")
    screen("review-mobile")
    size(1440)
    review = bc.api(f"/api/jobs/{jid}/review", token)
    c.eval("""qa('#job-review-detail [data-check][data-state=pass]').forEach(b=>b.click())""")
    wait(f"""q('{approve}') && !q('{approve}').disabled &&
        !q('#job-review-detail [data-check][data-state=pass]:not(.primary)')""", "逐项写入清单并放行")
    assert c.eval("""player.isConnected && player.currentTime===1.1 &&
        q('#job-review-note').value==='雨歇，第二集第一版'"""), "清单保留播放器"
    c.eval("q('.cr-preview > details:last-child').open=true")
    click('[data-jsign=approved][data-anchor="artifact:0"]')
    wait("""q('tr.sel')?.innerText.includes('整条待签') && q('.cr-head')?.innerText.includes('整条待签')
        && !q('[data-export-composition]')""", "单件签字不代替整条通过")
    board = f"/api/projects/{pid}/production?episode_id={eid}"
    assert bc.api(board, token)["overview"]["delivered_episodes"] == 0
    c.eval("window.signBody=null;" + note)
    click(approve)
    wait("!!window.signBody", "审核写操作")
    assert c.eval("signBody.base_version") == review["base_version"], "签字绑定预览版本"
    wait(f"""!!q('[data-export-composition="{cid}"]') && q('#job-review-detail .cr-head').innerText.includes('整条已通过')""",
         "通过后可直接下载")
    signs = bc.api(f"/api/jobs/{jid}/review", token)["signatures"]
    assert next(s for s in signs if s["anchor"] == "artifact")["note"] == "雨歇，第二集第一版"
    assert bc.api(board, token)["overview"]["delivered_episodes"] == 1
    screen("approved")
    # 签字后他人再排一版。当前按钮应定位刚才核对的旧版。
    newer = bc.api(uri, token, "POST", {"episode_id": eid})
    assert newer["id"] != cid
    wait("q('#job-review-detail video')?.readyState>=1", "签字后原版就绪")
    c.eval("q('#job-review-detail video').currentTime=1.2")
    wait("!q('#job-review-detail video').seeking", "签字后定位")
    click('[data-return-composition]')
    export = f'[data-composition-id="{cid}"] [data-export-composition="{cid}"]'
    original = f"""location.hash==='#composition/0/a{cid}' && !!q('{export}')
         && !!q('tr.sel [data-open-comp="{cid}"]')"""
    wait(original, "回到原成片版本")
    wait("Math.abs(q('.cp-video')?.currentTime-1.2)<0.04", "回到原版恢复复核位置")
    data = bc.api(f"/api/compositions/{cid}", token)
    with tempfile.TemporaryDirectory(prefix="fv-final-download-") as folder:
        c.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=folder)
        for selector in ("[data-export-composition]", "[data-download-composition]"):
            click(selector)
            end = time.monotonic() + 10
            while time.monotonic() < end:
                downloaded = [p for p in Path(folder).iterdir() if p.is_file() and not p.name.endswith(".crdownload")]
                if len(downloaded) == (1 if selector == "[data-export-composition]" else 2):
                    break
                time.sleep(.1)
        package, = Path(folder).glob("*.zip")
        with zipfile.ZipFile(package) as archive:
            assert "draft_content.json" in archive.namelist()
            assert any(n.endswith(".fcpxml") for n in archive.namelist())
        mp4, = [p for p in downloaded if p.suffix != ".zip"]
        assert hashlib.sha256(mp4.read_bytes()).hexdigest() == data["sha256"]
        print("通过 · 真浏览器下载工程包与当前版 MP4 字节校验", flush=True)
    # 旧页已有同一导出按钮，须等新文档挂载再核对路由、选中行和导出版本。
    bc.mc.reload_document(c, export, timeout=7)
    wait(original, "成片链接刷新仍是原版")
    assert not c.eval("window.__errs")


def main(frontend=None, screenshots=None):
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutation:
        source, old, new, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + source, old, new) as changed:
            try:
                main(frontend=changed)
            except AssertionError as error:
                assert expected in str(error), error
                print("已拦截 ·", expected)
            else:
                raise AssertionError("未拦截变异 " + args.mutation)
    else:
        main(screenshots=args.screenshots)
