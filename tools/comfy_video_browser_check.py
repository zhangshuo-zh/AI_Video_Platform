"""隔离空库与本机未运行的引擎。只验证模板切换、送单，不向 GPU 派发。"""
import json
import os
import sys
import time

import _harness as H
from proto_cdp_check import CDP

MUTATIONS = {
    "生成中心将 LTX 输出节点 42 改为 41": "LTX 交给保存视频节点",
    "预填时漏传节点图": "分镜预填 LTX 音画图",
    "恢复 Wan 时不清除工作流": "切换 Wan 清空 LTX 节点图",
}


def wait(cdp, expr):
    for _ in range(75):
        if cdp.eval(expr):
            return
        time.sleep(.15)
    raise AssertionError((expr, cdp.eval("document.body.innerText.slice(-550)")))


def main():
    work = H.temp_dir("fv-comfy-video-")
    for key, name in {"DB": "platform.db", "FILES": "files", "JOBS": "jobs", "WORKSPACE": "workspace"}.items():
        os.environ["FASTVIDEO_" + key] = str(work / name)
    H.prepare_backend_db(work / "platform.db", copy_live=False)
    sys.path.insert(0, str(H.BACKEND))
    from asset_detail_triage_browser_check import _admin_id, mint_admin_session
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs
    from repositories.content import episodes, shots
    from repositories.projects import projects
    from security import new_session_token

    pid = projects.create("双图视频", "", [], _admin_id())["id"]
    projects.mark_opened(pid)
    for name in ("甲", "乙"):
        engine_instances.create({"engine_code": "comfyui", "display_name": name,
                                 "endpoint": f"http://127.0.0.1:{H.free_port()}"})
    token, digest = new_session_token()
    mint_admin_session(digest, _admin_id())
    port = H.free_port()
    base = f"http://127.0.0.1:{port}"
    server = H.start_service(port)
    chrome = None
    try:
        H.wait_http(base + "/api/health")
        debug = H.free_port()
        chrome = H.launch_chrome(debug)
        cdp = CDP(H.wait_cdp(debug))
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCookie", name="fv_session", value=token, url=base, path="/", httpOnly=True)
        cdp.cmd("Page.enable")
        cdp.cmd("Page.addScriptToEvaluateOnNewDocument", source="""
          if (location.search === '?startup=1') {
            const orig = window.fetch;
            const gate = new Promise(resolve => { window.releaseRoutes = resolve; });
            window.fetch = async function(input, ...rest) {
              if (String(input?.url || input).includes('/api/providers/available')) {
                window.routeWait = true; await gate;
              }
              return orig.call(this, input, ...rest);
            };
          }""")
        cdp.cmd("Page.navigate", url=base + "/?startup=1#generate")
        wait(cdp, "!!document.querySelector('[data-new-job]')")
        wait(cdp, "!!window.routeWait")
        cdp.eval("document.querySelector('[data-new-job]').click()")
        assert cdp.eval("document.querySelector('#jm-capability').options.length===0"), "模型路线未就绪就打开了表单"
        cdp.eval("window.releaseRoutes()")
        wait(cdp, "document.querySelector('#jm-capability').options.length>0")

        def set_value(css, value):
            cdp.eval(f"""(() => {{
              const el = document.querySelector('{css}');
              el.value = '{value}';
              for (const ev of ['input','change']) el.dispatchEvent(new Event(ev,{{bubbles:true}}));
            }})()""")

        set_value("#jm-capability", "video")
        set_value("#jm-mode", "local")
        set_value("#jm-engine", "comfyui")
        wait(cdp, "!!document.querySelector('#jm-comfy-instance')")
        selected = cdp.eval("document.querySelector('#jm-comfy-instance').options[1].value")
        set_value("#jm-comfy-instance", selected)
        set_value("#jm-prompt", "海岸，低头回眸")
        set_value('[data-param="image"]', f"shots/{pid}/first.png")
        set_value('[data-param="seed"]', "121104")
        cdp.eval("document.querySelector('[data-ltx]').click()")
        wait(cdp, "document.querySelector('#jm-workflow').value.includes('SaveVideo')")
        assert cdp.eval("""document.querySelector('[data-param="output_node"]').value === '42'"""), "LTX 交给保存视频节点"
        cdp.eval("document.querySelector('[data-wan]').click()")
        assert not cdp.eval("document.querySelector('#jm-workflow').value"), "切换 Wan 清空 LTX 节点图"
        set_value('[data-param="last_frame_image"]', f"shots/{pid}/last.png")
        assert cdp.eval("document.querySelectorAll('#jm-reference-preview img').length") == 2
        cdp.eval("document.querySelector('#jm-submit').click()")
        for _ in range(50):
            if jobs.ids_for_project(pid):
                break
            time.sleep(.2)
        ids = jobs.ids_for_project(pid)
        assert len(ids) == 1, cdp.eval("document.body.innerText.slice(-650)")
        job = jobs.get(ids[0])
        params = json.loads(job["params_json"])
        assert job["model_code"] == "comfyui-video" and str(job["engine_instance_id"]) == selected
        assert params["image"].endswith("/first.png") and params["last_frame_image"].endswith("/last.png")
        assert params["frames"] == 49 and params["seed"] == 121104 and not params.get("workflow_json")
        print("OK 双实例选择、LTX 有声图、切换 Wan、首尾帧预览与送单")
        eid = episodes.create(pid, "推荐验收")["id"]
        for last, prompt, title in [(True, "岑听澜取下潮汐盘", "Wan 2.2"), (False, "雨夜紫衣女子反问", "LTX-2.5"),
                                    (True, "固定机位，行走后停步", "Wan 2.2"), (False, "行走停步", "LTX-2.5")]:
            sid = shots.create(eid, prompt, prompt, 2, [], first_frame_image=f"shots/{pid}/first.png",
                               last_frame_image=f"shots/{pid}/last.png" if last else "", negative_prompt="watermark" if last else "")["id"]
            cdp.cmd("Page.navigate", url=f"{base}/?accept={sid}#shot/0/a{sid}")
            wait(cdp, "!!document.querySelector('#sw-apply-plan')")
            assert title in cdp.eval("document.querySelector('#sw-video-plan').innerText")
            motion = "停步" in prompt
            assert cdp.eval("!!document.querySelector('#sw-route')") is (not last)
            checked = cdp.eval("document.querySelector('#sw-motion').checked")
            if motion:
                assert checked, "停步未自动编排"
            elif checked:
                cdp.eval("document.querySelector('#sw-motion').click()")
            cdp.eval("document.querySelector('#sw-apply-plan').click()")
            wait(cdp, "!!document.querySelector('#jm-workflow')")
            text = cdp.eval("document.querySelector('#jm-prompt').value")
            if motion:
                assert text.startswith(prompt) and "Short low steps" in text and "Both feet" in text
                if last:
                    neg = cdp.eval("""document.querySelector('[data-param="negative_prompt"]').value""")
                    assert "watermark" in neg and "floating feet" in neg, neg
                else:
                    assert "floating feet" not in text
            else:
                assert text == prompt
            assert cdp.eval("document.querySelector('#jm-engine').value") == 'comfyui'
            assert cdp.eval("""document.querySelector('[data-param="image"]').value""").endswith("/first.png")
            if last:
                assert cdp.eval("""document.querySelector('[data-param="last_frame_image"]').value""").endswith("/last.png")
                assert cdp.eval("""document.querySelector('[data-param="frames"]').value""") == "33"
                assert not cdp.eval("document.querySelector('#jm-workflow').value")
            else:
                assert 'SaveVideo' in cdp.eval("document.querySelector('#jm-workflow').value"), "分镜预填 LTX 音画图"
                assert cdp.eval("""document.querySelector('[data-param="frames"]').value""") == "49"
            assert jobs.ids_for_project(pid) == ids
            print("OK 推荐预填", title, "保持首帧、参数，未自动提交")
    finally:
        if chrome:
            chrome.terminate()
        server.terminate()


if __name__ == "__main__":
    main()
