"""隔离空库验收提交前显存与费用。--samples 可指向两镜验收目录，仅读回执及视频。"""

import argparse
import hashlib
import json
import time
from pathlib import Path
from shutil import copyfile

import production_browser_check as bc
from comfy_video_browser_check import wait

MUTATIONS = {"降低 LTX 尺寸但不改节点图": "缩小节点图并保留帧数和种子"}
SPECS = (("wan", "岑听澜取下潮汐盘", 2, 168021, 29181325530), ("ltx", "雨夜女子反问", 3.7, 102495, 33388590940))


def run(c, token, samples, out, references):
    import jobfiles
    from config import FILES_DIR, FRONTEND_DIR
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs
    from repositories.projects import projects
    from runners_pkg.comfyui_workflow import _comfyui_workflow_payload

    def post(path, **body):
        return bc.api("/api/" + path, token, "POST", body)

    pid = post("projects", name="两镜资源验收")["id"]
    eid = post(f"projects/{pid}/episodes", title="试拍")["id"]
    projects.mark_opened(pid)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    ids = {}
    for gb in (32, 24, 48):
        label = "RTX 4080 SUPER" if gb == 32 else f"模拟 {gb} GiB"
        ids[gb] = engine_instances.create(
            {
                "engine_code": "comfyui",
                "display_name": label,
                "gpu_name": label,
                "endpoint": f"http://127.0.0.1:{bc.mc.H.free_port()}",
                "vram_gb": gb,
                "hourly_price_micros": 1580000,
                "currency": "CNY",
            }
        )["id"]
    receipts = json.loads((samples / "metrics.json").read_text())["clips"] if samples else []
    seen = {}

    def pick(selector, value):
        c.eval(f"""(() => {{ const el=document.querySelector({json.dumps(selector)});
            el.value={json.dumps(str(value))}; el.dispatchEvent(new Event('change',{{bubbles:true}})); }})()""")

    def act(text):
        c.eval(f"""[...document.querySelectorAll('[data-budget-apply]')]
            .find(b=>b.innerText.includes({json.dumps(text)})).click()""")

    def expect(risk):
        wait(c, f"""document.querySelector('[data-budget-risk]')?.dataset.budgetRisk==='{risk}'""")
        return c.eval("document.querySelector('#jm-forecast').innerText")

    for name, summary, duration, ms, peak in SPECS:
        dual = name == "wan"
        params = {
            "first_frame_image": f"shots/{pid}/first.png",
            "last_frame_image": f"shots/{pid}/end.png" if dual else "",
        }
        if references:
            for key, source_name in (
                ("first_frame_image", "exp_hand_start_v3b.png" if dual else "exp_cast_villain.png"),
                ("last_frame_image", "exp_hand_end.png"),
            ):
                if params[key]:
                    params[key] = f"shots/{pid}/{source_name}"
                    dest = FILES_DIR / params[key]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    copyfile(references / source_name, dest)
        sid = post(f"episodes/{eid}/shots", summary=summary, prompt=summary, duration=duration, **params)["id"]
        plan = bc.api(f"/api/shots/{sid}/workbench", token)["video_plan"]
        assert plan["workflow"] == ("wan-i2v" if dual else "ltx-av")
        spec = dict(plan["params"], seed=121104)
        if not dual:
            spec["workflow_json"] = (FRONTEND_DIR / "workflows/ltx-av.json").read_text()
        job = post(
            "jobs",
            project_id=pid,
            episode_id=eid,
            shot_id=sid,
            **plan["route"],
            engine_instance_id=ids[32],
            prompt=summary,
            params=spec,
        )
        jid = job["id"]
        assert jobs.claim_next("replay", 60)["id"] == jid and jobs.set_running(jid, "replay")
        paths = []
        clip = {
            "execution_ms": ms,
            "gpu": {"samples": 10, "total_bytes": 33796456448, "peak_bytes": peak},
            "wall_ms": ms + 60000,
            "prompt_id": name,
            "info": {},
        }
        if samples:
            clip = next(item for item in receipts if item["video"] == name + ".mp4")
            source = samples / (name + ".mp4")
            assert hashlib.sha256(source.read_bytes()).hexdigest() == clip["sha256"]
            assert (clip["execution_ms"], clip["gpu"]["peak_bytes"]) == (ms, peak)
            target = jobfiles.ensure_dirs(jid)[1] / source.name
            copyfile(source, target)
            paths = [jobfiles.relative(target)]
        metrics = {
            "execution_ms": clip["execution_ms"],
            "gpu": clip["gpu"],
            "transfer_ms": clip.get("transfer_ms"),
        }
        resources = {
            "generation": {
                "workflow": plan["title"],
                "gpu_name": "RTX 4080 SUPER",
                "hourly_micros": 1580000,
                "currency": "CNY",
            },
            "provider": {"comfy_metrics": metrics, "response_meta": clip["info"]},
        }
        jobs.succeed(
            jid,
            "replay",
            "",
            paths,
            clip["wall_ms"],
            resources=resources,
            provider_request_id=clip["prompt_id"],
        )
        expected_count = len(jobs.ids_for_project(pid))
        query = {
            k: spec[k] for k in ("width", "height", "frames", "fps", "steps", "workflow_json") if k in spec
        }
        seen[name] = {
            gb: post(f"projects/{pid}/video-forecast", instance_id=i, last_frame=dual, **query)
            for gb, i in ids.items()
        }
        c.cmd("Page.navigate", url=bc.BASE + f"/?replay={sid}#shot/0/a{sid}")
        wait(c, "!!document.querySelector('#sw-apply-plan')")
        c.eval("document.querySelector('#sw-apply-plan').click()")
        wait(c, "!!document.querySelector('#jm-comfy-instance')")
        pick("#jm-comfy-instance", ids[32])
        pick('[data-param="seed"]', 121104)
        text = expect("room" if dual else "tight")
        print(name, text, flush=True)
        assert str(ms / 1000) in text and ("0.073743" if dual else "0.044984") in text
        assert "单次参考" in text and ("27.18" if dual else "31.10") in text
        bc.viewport(c, 1440, 980)
        c.eval("document.querySelector('#jm-forecast').scrollIntoView({block:'center'})")
        bc.capture(c, out, name + "-32")
        # 切卡后同一事件循环立即点击，预估未返回时不应把超容量任务悄悄送单。
        c.eval(f"""(() => {{
          const el=document.querySelector('#jm-comfy-instance');
          el.value='{ids[24]}'; el.dispatchEvent(new Event('change',{{bubbles:true}}));
          document.querySelector('#jm-submit').click();
        }})()""")
        text = expect("over")
        wait(c, "!document.querySelector('#jm-submit').disabled")
        assert "显存风险" in c.eval("document.querySelector('#jm-submit').innerText")
        assert len(jobs.ids_for_project(pid)) == expected_count
        assert "其他节点参考" in text and "费用待测" in text and "单次参考" not in text
        assert "降低分辨率" in text
        bc.viewport(c, 1440, 980)
        c.eval("document.querySelector('#jm-forecast').scrollIntoView({block:'center'})")
        bc.capture(c, out, name + "-24")
        bc.viewport(c, 390, 844)
        assert c.eval(
            "document.querySelector('#jm-forecast').scrollWidth <= document.querySelector('#jm-forecast').clientWidth + 1"
        )
        bc.viewport(c, 1440, 980)
        act("换至 #" + str(ids[48]))
        assert "48.00" in expect("room")
        pick("#jm-comfy-instance", ids[24])
        expect("over")
        act("降低分辨率")
        if dual:
            assert c.eval(
                """document.querySelector('[data-param="last_frame_image"]').value.endsWith('end.png')"""
            )
            assert "624×352" in expect("unknown")
        else:
            assert c.eval("""JSON.parse(document.querySelector('#jm-workflow').value)['6'].inputs.width===384
                && document.querySelector('[data-param="frames"]').value==='89'
                && document.querySelector('[data-param="seed"]').value==='121104'"""), (
                "缩小节点图并保留帧数和种子"
            )
            assert "768×448" in expect("unknown")
            c.eval("document.querySelector('[data-ltx]').click()")
            expect("over")
            act("改用 Wan")
            assert "Wan 2.2" in expect("unknown")
            assert not c.eval("document.querySelector('#jm-workflow').value")
            assert c.eval("""document.querySelector('[data-param="frames"]').value==='89'""")
        assert len(jobs.ids_for_project(pid)) == expected_count
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        if not dual:
            c.eval("document.querySelector('[data-ltx]').click()")
            expect("over")
            act("降低分辨率")
            expect("unknown")
        # 隔离队列没有 Worker。显式送单后检查最终节点图，立即取消测试作业。
        c.eval("document.querySelector('#jm-submit').click()")
        for _ in range(50):
            if len(jobs.ids_for_project(pid)) > expected_count:
                break
            time.sleep(0.1)
        queued = jobs.get(max(jobs.ids_for_project(pid)))
        assert queued["status"] == "queued", c.eval("document.body.innerText.slice(-500)")
        assert queued["engine_instance_id"] == ids[24]
        actual = json.loads(queued["params_json"])
        freeze = json.loads(queued["forecast_json"])
        assert freeze["risk"] == "unknown" and not freeze["ms"] and not freeze["reference_ms"]
        graph = _comfyui_workflow_payload(summary, actual, video=True)
        inputs = graph["5" if dual else "6"]["inputs"]
        assert (inputs["width"], inputs["height"]) == ((624, 352) if dual else (384, 224))
        assert (freeze["width"], freeze["height"]) == ((624, 352) if dual else (768, 448))
        assert actual["seed"] == 121104 and inputs["length"] == spec["frames"]
        assert ("end_image" in inputs) if dual else graph["42"]["class_type"] == "SaveVideo"
        assert jobs.request_cancel(queued["id"])["status"] == "cancelled"
        print("通过", name, "换节点、保留约束、未自动提交、降档送单及最终节点图核对", flush=True)
    if out:
        (out / "preview.json").write_text(json.dumps(seen, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--references", type=Path)
    args = parser.parse_args()
    with bc.isolated_browser(bc.FORM_RECORDER) as (client, session):
        run(client, session, args.samples, args.out, args.references)
