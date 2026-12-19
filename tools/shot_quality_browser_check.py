"""空库从视频回收走到工作台。默认生成一次闪白的测试片，可另传含 wan.mp4 和 ltx.mp4 的 --samples 目录。"""
import argparse
import hashlib
import json
import math
import subprocess
from contextlib import nullcontext
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

import production_browser_check as bc
from comfy_video_browser_check import wait

MUTATIONS = {"回放区间丢失结束时间": "复核区间带入局部返工"}


def controls(samples, folder):
    """已知样片的反例，坐标仅用于构造取盘镜头的测试输入。"""
    wan, ltx = str(samples / "wan.mp4"), str(samples / "ltx.mp4")
    commands = {
        "series": ["-i", wan, "-vf", "drawbox=color=white:t=fill:enable='eq(n,6)+eq(n,16)+eq(n,26)'",
                   "-c:v", "libx264", "-preset", "fast"],
        "offset": ["-i", ltx, "-itsoffset", "0.4", "-i", ltx, "-map", "0:v", "-map", "1:a", "-c", "copy"],
        "duplicate": ["-i", wan, "-filter_complex",
                      "[0:v]split[v][s];[s]crop=104:104:500:60,format=yuva420p,"
                      "geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='if(lte(hypot(X-52,Y-52),48),255,0)'[item];"
                      "[v][item]overlay=x=378:y=244:enable='gte(t,1.32)'", "-c:v", "libx264", "-pix_fmt", "yuv420p"],
    }
    for name, cmd in commands.items():
        path = folder / (name + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", *cmd, str(path)], check=True)
        yield path, 24 if name == "offset" else 16


def run(c, token, args, folder):
    import jobfiles
    import worker
    from config import FILES_DIR, FRONTEND_DIR
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs
    from repositories.projects import projects

    def post(path, **data):
        return bc.api("/api/" + path, token, "POST", data)

    pid = post("projects", name="生成视频质检")["id"]
    eid = post(f"projects/{pid}/episodes", title="收片复核")["id"]
    projects.mark_opened(pid)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    endpoint = "http://127.0.0.1:18120"
    instance = engine_instances.create(dict(engine_code="comfyui", display_name="离线回放", endpoint=endpoint))
    if args.ollama_port:
        engine_instances.create(dict(engine_code="ollama", display_name="本机视觉",
                                     endpoint=f"http://127.0.0.1:{args.ollama_port}"))
    files = []
    if args.samples:
        files.extend([(args.samples / "wan.mp4", 16), (args.samples / "ltx.mp4", 24)])
    sample = folder / "control.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x192:r=16",
                    "-vf", "drawbox=color=white:t=fill:enable='eq(n,12)'", "-frames:v", "33",
                    "-c:v", "libx264", str(sample)], check=True)
    files.append((sample, 16))
    if args.controls:
        files.extend(controls(args.samples, folder))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    for number, (source, fps) in enumerate(files, 1):
        name = source.stem
        prompt = "雨夜女子反问" if fps == 24 else "岑听澜取下潮汐盘"
        # 只为隔离作业构造有效输入，不调用生成引擎。
        head = f"shots/{pid}/{name}.png"
        (FILES_DIR / head).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-frames:v", "1", str(FILES_DIR/head)],
                       check=True)
        sid = post(f"episodes/{eid}/shots", summary=prompt, prompt=prompt, duration=3.7 if fps == 24 else 2,
                   first_frame_image=head, last_frame_image=head if fps == 16 else "")["id"]
        url = f"/api/shots/{sid}/workbench"
        plan = bc.api(url, token)["video_plan"]
        params = dict(plan["params"], seed=121104)
        if fps == 24:
            params["workflow_json"] = (FRONTEND_DIR / "workflows/ltx-av.json").read_text()
        jid = post("jobs", project_id=pid, episode_id=eid, shot_id=sid, **plan["route"], params=params,
                   prompt=prompt, engine_instance_id=instance["id"])["id"]

        def replay(job, spec, log, wid, extra):
            target = jobfiles.ensure_dirs(jid)[1] / source.name
            copyfile(source, target)
            extra["generation"] = spec.meta["generation"]
            return [jobfiles.relative(target)], 1234, "replay-" + name

        technical = name in ("control", "series", "offset")
        vision = patch("config.SHOT_QC_MODEL", "off") if technical else nullcontext()
        with vision, patch.object(worker, "_run_spec", replay), patch(
                "runners_pkg.image._probe_job_engine", return_value=(None, endpoint, "")):
            assert worker.run_once("qc-replay") == jid
        row = bc.api(url, token)["videos"]["jobs"][0]
        assert row["status"] == "succeeded" and row["elapsed_ms"] == 1234, row.get("error_message")
        report, = row["quality"]
        assert not row["sign"] and report["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        if args.out:
            (args.out / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        checks = report["checks"]
        if name == "control":
            assert report["recommendation"] == "repair" and checks["flicker"]["events"] == 1
        elif name == "series":
            assert report["recommendation"] == "rerun" and checks["flicker"]["events"] == 3
        elif name == "offset":
            assert report["recommendation"] == "repair" and checks["av_sync"]["start_delta_ms"] >= 300
        elif args.ollama_port:
            assert report["model"] and len(report["times_ms"]) == 5
            if name == "duplicate":
                assert report["recommendation"] == "repair" and checks["duplicate"]["state"] == "risk"
            else:
                assert report["recommendation"] == "review" and checks["duplicate"]["state"] != "risk"
        if name == "wan":
            assert checks["av_sync"]["state"] == "na" and checks["flicker"]["frames"] == 33
        if name == "ltx":
            assert checks["av_sync"]["end_delta_ms"] == -18 and checks["flicker"]["frames"] == 89
        c.cmd("Page.navigate", url=bc.BASE+f"/?qc={sid}#shot/0/a{sid}")
        wait(c, "document.querySelectorAll('[data-qc-code]').length===5")
        c.eval("""document.querySelector('[data-panel=review]').click();
          window.panel=document.querySelector('[data-shot-quality]');panel.open=true;
          panel.scrollIntoView({block:'center'});true""")
        assert c.eval("panel.dataset.shotQuality") == report["recommendation"]
        assert c.eval("panel.offsetWidth>0 && panel.innerText.includes('音画同步')")
        for width in (1280, 390):
            c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=width<500)
            c.eval("panel.scrollIntoView({block:'center'})")
            assert c.eval("panel.scrollWidth<=panel.clientWidth+1"), width
            bc.capture(c, args.out, f"{name}-{width}")
        c.cmd("Emulation.clearDeviceMetricsOverride")
        code = ("flicker" if name in ("control", "series") else
                "duplicate" if name in ("wan", "duplicate") else "identity")
        item = checks[code]
        if "start_ms" in item:
            start, end = item["start_ms"]/1000, item["end_ms"]/1000
            c.eval(f"""window.clip=document.querySelector('#sw-review-target video');clip.muted=true;
               panel.querySelector('[data-qc-code={code}] [data-note-play]').click()""")
            wait(c, f"clip.currentTime>={start} && clip.currentTime<={end+.1}")
            c.eval("document.querySelector('#sw-segment').click()")
            wait(c, "!!document.querySelector('#sr-in')?.value")
            actual = c.eval("['#sr-in','#sr-out'].map(s=>Number(document.querySelector(s).value))")
            assert actual == [math.floor(start*fps+1e-6)+1, math.ceil(end*fps)], ("复核区间带入局部返工", actual)
            print(name, "回放并带入帧", actual, flush=True)
        assert not c.eval("window.__errs?.length")
        assert len(jobs.ids_for_project(pid)) == number
        print("通过", name, report["recommendation"], flush=True)


def main(args, frontend=None):
    with TemporaryDirectory() as tmp, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        run(c, token, args, Path(tmp))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--mutation", action="store_true")
    parser.add_argument("--controls", action="store_true", help="附加双盘、三次白闪和音轨偏移反例")
    options = parser.parse_args()
    if options.controls and not (options.samples and options.ollama_port):
        parser.error("--controls 需要两镜样片和本机视觉模型端口")
    if not options.mutation:
        main(options)
    else:
        with bc.mutated_frontend("js/shot-quality.js", 'data-note-end="${end / 1000}"', "") as changed:
            try:
                main(options, changed)
            except AssertionError as error:
                assert "复核区间带入局部返工" in str(error), error
                print("已拦截回放结束时间丢失")
            else:
                raise AssertionError("未能拦截回放结束时间丢失")
