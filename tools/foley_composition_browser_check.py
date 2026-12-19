#!/usr/bin/env python3
"""Run the composition foley editor against the real API in an isolated project."""
import argparse
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

import _harness as H
from proto_cdp_check import CDP


def wait(cdp, expression):
    for _ in range(80):
        result = cdp.eval(expression)
        if result:
            return result
        time.sleep(.25)
    raise AssertionError(cdp.eval("document.querySelector('[data-foley-status]')?.textContent || document.title") + str(cdp.eval("document.querySelector('#cp-modal-err')?.textContent")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    args = parser.parse_args()
    case = args.case.resolve()
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    isolated = H.temp_dir("fv-foley-")
    for key, name in {"DB":"platform.db","FILES":"files","JOBS":"jobs","WORKSPACE":"workspace"}.items():
        os.environ["FASTVIDEO_"+key] = str(isolated/name)
    H.prepare_backend_db(isolated/"platform.db", copy_live=False)
    sys.path.insert(0, str(H.BACKEND))
    from asset_detail_triage_browser_check import _admin_id, mint_admin_session
    from repositories.projects import projects
    from security import new_session_token

    admin = _admin_id()
    project = projects.create("潮汐异动网页验收", "", [], admin)
    projects.mark_opened(project["id"])
    import jobfiles
    import services
    import worker
    from repositories.content import episodes, shots
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    episode = episodes.create(project["id"], "潮汐异动")
    shot = shots.create(episode["id"], "已锁定的四镜头样片", "", 8.75, [])
    source = jobs.create({
        "project_id": project["id"], "episode_id": episode["id"], "shot_id": shot["id"],
        "capability":"video", "kind":"video_local", "execution_mode":"local",
        "provider_code":"mock", "model_code":"mock-1", "adapter_version":"mock",
        "prompt_snapshot":"导入第十九版锁定画面", "params":{}, "input_refs":[], "created_by":admin,
    })
    assert jobs.claim_next("foley-test", 60)["id"] == source["id"]
    _, source_files = jobfiles.ensure_dirs(source["id"])
    picture = source_files/"tide19.mp4"
    shutil.copyfile(case.parent/"tide19.mp4",picture)
    jobs.succeed(source["id"],"foley-test","",[jobfiles.relative(picture)],10)
    reviews.upsert_sign(project_id=project["id"],target_kind=reviews.JOB,target_id=source["id"],
                        gate_id=None,base_version=services.artifact_version(jobs.get(source["id"])),
                        anchor="artifact",decision="approved",note="已核对基准画面",user_id=admin)
    import wave

    from repositories.audio import clips

    for kind, filename in [("narration", "测试旁白.wav"), ("music", "测试配乐.wav")]:
        asset = source_files / (kind + ".wav")
        shutil.copyfile(case / filename, asset)
        with wave.open(str(asset), "rb") as wav:
            duration = round(wav.getnframes() * 1000 / wav.getframerate())
        clip = clips.create(project_id=project["id"], episode_id=episode["id"],
                            shot_id=shot["id"] if kind == "narration" else None,
                            kind=kind, speaker="测试", text="", created_by=admin)
        clips.finish(clip["id"], status="ready", path=jobfiles.relative(asset),
                     duration_ms=duration)
    token, digest = new_session_token()
    mint_admin_session(digest, admin)
    port = H.free_port()
    base = f"http://127.0.0.1:{port}"
    server = H.start_service(port)
    chrome = None
    try:
        H.wait_http(base+"/api/health")
        debug = H.free_port()
        chrome = H.launch_chrome(debug)
        cdp = CDP(H.wait_cdp(debug))
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCookie", name="fv_session", value=token, url=base, path="/", httpOnly=True)
        cdp.cmd("Page.navigate", url=base+"/#composition")
        wait(cdp,"document.querySelector('[data-foley]') !== null")
        cdp.eval("document.querySelector('[data-foley]').open = true")
        root = cdp.cmd("DOM.getDocument")["root"]["nodeId"]
        recipe = json.loads((case/"workflow.json").read_text())
        for selector, paths in [
            ("recipe", [case/"workflow.json"]),
            ("stems", [case/track["file"] for track in recipe["tracks"].values()]),
            ("video", [case.parent/"tide19.mp4"]),
        ]:
            node = cdp.cmd("DOM.querySelector", nodeId=root, selector=f"[data-foley-{selector}]")["nodeId"]
            cdp.cmd("DOM.setFileInputFiles", nodeId=node, files=list(map(str,paths)))
        wait(cdp,"document.querySelector('[data-foley-status]').textContent === '四条轨道已载入'")
        assert cdp.eval("document.querySelectorAll('[data-foley-tracks] button').length") == 4
        for index in range(4):
            cdp.eval(f"document.querySelectorAll('[data-foley-tracks] button')[{index}].click()")
            wait(cdp,"document.querySelector('[data-foley-audio]').readyState >= 2")
        cdp.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(isolated))

        cdp.eval("document.querySelector('[data-foley-project-save]').click()")
        wait(cdp,"document.querySelector('[data-foley-status]').textContent.startsWith('已保存到项目')")
        cdp.cmd("Page.reload")
        wait(cdp,"document.querySelector('[data-foley-status]')?.textContent === '已恢复项目拟音配置'")
        revision = cdp.eval(f"fetch('/api/projects/{project['id']}/foley').then(r=>r.json()).then(r=>r.revision)")
        cdp.eval("""(() => {
          document.querySelector('[data-new-comp]').click();
          document.querySelector('#cp-fps').value='16';
          document.querySelector('#cp-foley').checked=true;
          document.querySelector('#cp-source-audio').value='off';
          document.querySelector('[data-cp-gain="narration"]').value='-5';
          document.querySelector('[data-cp-gain="music"]').value='-8';
        })()""")
        wait(cdp,"!document.querySelector('#cp-pre')?.textContent.includes('正在检查')")
        cdp.eval("document.querySelector('[data-cp-ok]').click()")
        comp = wait(cdp,f"fetch('/api/projects/{project['id']}/compositions').then(r=>r.json()).then(a=>a[0])")
        comp_id, job_id = comp["id"], comp["job_id"]
        read_comp = f"fetch('/api/compositions/{comp_id}').then(r=>r.json())"
        snapshot = cdp.eval(read_comp)["timeline"]["foley"]
        assert snapshot["revision"] == revision
        assert cdp.eval(read_comp)["params"]["source_audio"] == "off", "原片已有混音，重做拟音时须关闭原声"
        assert len(cdp.eval(read_comp)["audio"]) == 6
        assert cdp.eval(read_comp)["params"]["audio_gains_db"] == {
            "original": 0, "dialogue": 0, "narration": -5, "music": -8
        }
        cdp.eval("""(() => {
          const points=document.querySelectorAll('[data-foley-tracks] input');
          points[8].value='3.740';
          points[8].dispatchEvent(new Event('input',{bubbles:true}));
          document.querySelector('[data-foley-project-save]').click();
        })()""")
        wait(cdp,"document.querySelector('[data-foley-status]').textContent.startsWith('已保存到项目')")
        latest = cdp.eval(f"fetch('/api/projects/{project['id']}/foley').then(r=>r.json())")
        assert latest["revision"] != revision and latest["recipe"]["cues"][4]["at"] == 3.74
        assert cdp.eval(read_comp)["timeline"]["foley"] == snapshot
        assert worker.run_once("foley-composition-test") == job_id
        complete = cdp.eval(read_comp)
        assert complete["status"] == "succeeded", complete
        export_url = f"/api/compositions/{comp_id}/export-bundle.zip"
        assert cdp.eval(f"fetch('{export_url}').then(r=>r.status)") == 422
        cdp.cmd("Page.reload")
        open_selector = json.dumps(f'[data-open-comp="{comp_id}"]')
        wait(cdp,f"document.querySelector({open_selector}) !== null")
        cdp.eval(f"document.querySelector({open_selector}).click()")
        wait(cdp,"document.querySelector('[data-go-foley-review]') !== null")
        cdp.eval("document.querySelector('[data-go-foley-review]').click()")
        sign = '[data-jsign="approved"][data-anchor="artifact"]'
        wait(cdp,f"document.querySelector({json.dumps(sign)}) !== null")
        checklist_query = f"fetch('/api/jobs/{job_id}/review-checklist').then(r=>r.json())"
        checklist = cdp.eval(checklist_query)
        assert not checklist["counts"]["auto_blocking"], checklist
        for code in checklist["missing"]:
            control = json.dumps(f'[data-check="{code}"][data-state="pass"]')
            wait(cdp,f"document.querySelector({control}) !== null")
            cdp.eval(f"document.querySelector({control}).click()")
            wait(cdp, f"document.querySelector({control})?.classList.contains('primary')")
        wait(cdp,f"!document.querySelector({json.dumps(sign)})?.disabled")
        cdp.eval(f"document.querySelector({json.dumps(sign)}).click()")
        review_query = f"fetch('/api/jobs/{job_id}/review').then(r=>r.json())"
        wait(cdp,review_query+".then(r=>r.signatures?.some(s=>s.anchor==='artifact'&&s.decision==='approved'))")
        cdp.eval("window.dispatchEvent(new CustomEvent('app:go',{detail:'composition'}))")
        open_selector = json.dumps(f'[data-open-comp="{comp_id}"]')
        export_selector = json.dumps(f'a[href="{export_url}"]')
        wait(cdp,f"document.querySelector({open_selector}) !== null")
        cdp.eval(f"document.querySelector({open_selector}).click()")
        wait(cdp,f"document.querySelector({export_selector}) !== null")
        cdp.eval(f"document.querySelector({export_selector}).click()")
        for _ in range(80):
            files = list(isolated.glob("*_bundle.zip"))
            if files:
                break
            time.sleep(.25)
        assert files, "未下载正式成片工程包"
        target = case/"旁白配乐正式审核导出.zip"
        shutil.copyfile(files[0],target)
        with zipfile.ZipFile(target) as package:
            assert len([name for name in package.namelist() if name.startswith("audio/")]) == 6
            assert json.loads(package.read("foley/workflow.json")) == snapshot["recipe"]
            (case/"旁白配乐正式审核版.mp4").write_bytes(package.read("S01E01.mp4"))
        print("OK 项目保存及恢复、冻结后重存、真实 worker 合成、审核前拦截、网页签字和工程包下载")
    finally:
        if chrome:
            chrome.terminate()
        server.terminate()


if __name__ == "__main__":
    main()
