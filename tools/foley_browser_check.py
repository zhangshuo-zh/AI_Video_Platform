#!/usr/bin/env python3
"""Run the composition foley editor against the real API in an isolated project."""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import _harness as H
from proto_cdp_check import CDP

ROOT = Path(__file__).resolve().parents[1]


def wait(cdp, expression):
    for _ in range(80):
        result = cdp.eval(expression)
        if result:
            return result
        time.sleep(.25)
    raise AssertionError(cdp.eval("document.querySelector('[data-foley-status]')?.textContent || document.title"))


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

        def preview(filename):
            cdp.eval("document.querySelector('[data-foley-preview]').click()")
            wait(cdp,"document.querySelector('[data-foley-player]').readyState >= 2")
            assert abs(cdp.eval("document.querySelector('[data-foley-player]').duration")-8.75)<.04
            cdp.eval("document.querySelector('[data-foley-export]').click()")
            for _ in range(80):
                if (isolated/"foley-preview.mp4").exists():
                    break
                time.sleep(.25)
            shutil.move(isolated/"foley-preview.mp4",case/filename)

        preview("网页复现十九版.mp4")
        slider = "document.querySelectorAll('[data-foley-tracks] input')[8]"
        before = cdp.eval(slider+".labels[0].querySelector('output').textContent")
        cdp.eval(f"""(() => {{
          const cue={slider}; cue.focus();
          for (let i=0;i<300;i++) cue.stepUp();
          cue.dispatchEvent(new Event('input',{{bubbles:true}}));
          const wind=document.querySelectorAll('[data-foley-tracks] input')[1];
          wind.value=-2; wind.dispatchEvent(new Event('input',{{bubbles:true}}));
        }})()""")
        after = cdp.eval(slider+".labels[0].querySelector('output').textContent")
        assert "3.440" in before and "3.740" in after and before.split("压低 ")[1]!=after.split("压低 ")[1]
        assert cdp.eval("document.querySelector('[data-foley-export]').disabled")
        preview("网页调整解扣示例.mp4")
        print("OK 四轨试听、音量编辑、动作点与压低区间联动、两次预览与下载", before, after)
    finally:
        if chrome:
            chrome.terminate()
        server.terminate()


if __name__ == "__main__":
    main()
