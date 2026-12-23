"""模型工作区。隔离历史回执，测试不会向供应商发请求。"""
import argparse
import json
import os
import shutil
from pathlib import Path

from desktop_workspace_browser_check import SCRIPT, bc, seed
from view_density_browser_check import MEASURE
from desktop_training_case import (TRAINING, ANGLE_ERROR, ANGLE_MUTATION, seed_training, training_probe)

MODELS = ("catalogue", "compare", "price", "trial", "devices", "disabled")
MUTATIONS = ("js/workspace/model-selection.js", "(j.engine_instance_id ?? null)===nodeId", "true")
EXPECTED = "对照必须使用所选实例的样本"


def model_probe():
    return ("\nwindow.prepParts=" + json.dumps(MODELS) + ";\n"
            + Path(__file__).with_name("desktop_models_probe.js").read_text())


def seed_models(token, pid, eid, rows):
    import jobfiles
    from db import get_conn
    from repositories.jobs import jobs
    from repositories.engine_instances import engine_instances
    from repositories.model_center import model_center

    def node(name, port, cloud, gb, rate, enabled=True):
        return engine_instances.create(dict(engine_code="comfyui", endpoint=f"http://127.0.0.1:{port}",
            display_name=name, gpu_name=name, vram_gb=gb, hourly_price_micros=rate,
            cloud_provider=cloud, currency="CNY", enabled=int(enabled)))["id"]

    left = node("RTX 3090", 18253, "autodl", 24, 1580000)
    right = node("工作室 GPU", 18254, "local", 16, 2400000)
    off = node("备用节点", 18255, "manual", 32, None, False)
    reg = model_center.create(dict(capability="image", backend="local", provider="draw_things",
        model_code="noobai-xl-epsilon-11", display_name="旧版绘图", engine_code="draw_things",
        enabled=False, source="local", created_by=bc.mc._admin_id()))
    ids = []
    for i, (instance, gpu) in enumerate(((right, "工作室 GPU"), (left, "RTX 3090"))):
        jid = jobs.create(dict(project_id=pid, episode_id=eid, shot_id=rows[i][0], capability="image",
            kind="image", execution_mode="local", provider_code="comfyui", model_code="comfyui-workflow",
            adapter_version="fixture", prompt_snapshot="海风吹起发梢，少女回望潮水。", params={"seed": 121104+i},
            input_refs=[], created_by=bc.mc._admin_id()))["id"]
        _, outputs = jobfiles.ensure_dirs(jid)
        target = outputs / "result.png"
        shutil.copyfile(bc.mc.TMP / f"files/shots/{pid}/frame-{3+i}.png", target)
        gpu_data = dict(samples=5, total_bytes=24*2**30, peak_bytes=18*2**30)
        meter = dict(generation=dict(gpu_name=gpu, hourly_micros=2400000 if not i else 1580000, currency="CNY"),
                     provider=dict(comfy_metrics=dict(execution_ms=60000, gpu=gpu_data)))
        # 已成功的历史夹具，无 Worker。两台机器的显存与计时均为测试值。
        with get_conn() as conn:
            conn.execute("""UPDATE job SET status='succeeded', engine_instance_id=?, resources_json=?,
                result_paths_json=?, elapsed_ms=62500, finished_at=datetime('now','localtime') WHERE id=?""",
                (instance, json.dumps(meter), json.dumps([jobfiles.relative(target)]), jid))
        ids.append(jid)
    return dict(left=left, right=right, off=off, disabled=reg["id"], rightJob=ids[0], leftJob=ids[1])


def execute(args, frontend=None):
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1")
    probe, populate, steps = ((training_probe, seed_training, TRAINING) if args.training else
                              (model_probe, seed_models, MODELS))
    script = SCRIPT + "\nwindow.readPrepView=()=>" + MEASURE + ";\n" + probe()
    with bc.isolated_browser(script, frontend=frontend) as (c, token):
        sample = populate(token, *seed(token, args.tide))
        sample["writable"] = True
        bc.viewport(c, args.width, 844 if args.width < 500 else min(1440,round(args.width * .62)))
        c.cmd("Page.bringToFront")
        c.cmd("Page.navigate", url=bc.BASE + "/")
        assert bc.wait_for(c, "visible(q('[data-map-project]'))")
        c.eval("window.prepArgs=" + json.dumps(sample))
        report = []
        for mode in ["day"] if args.mutation else ["day", "night"]:
            for name in steps:
                row = c.eval("window.probePreparation(window.prepArgs," + json.dumps(name) + "," + json.dumps(mode)
                    + ").catch(e=>({error:String(e),hash:location.hash,body:q('#view-root')?.innerText.slice(0,390),errors:window.__errs}))")
                print(name, row, flush=True)
                bc.capture(c, args.screenshots, f"{mode}-{name}", delay=320)
                assert not row.get("error"), row.get("error")
                assert row["small"] == 0 and row["spill"] == 0
                report.append(row)
        assert not args.mutation, "未检出注入的对照错误"
        assert c.eval("window.__errs.length===0")
        if args.screenshots:
            (args.screenshots/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print("PASS",len(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tide", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--width", default=1470, type=int)
    parser.add_argument("--mutation", action="store_true")
    parser.add_argument("--training", action="store_true")
    args = parser.parse_args()
    mutation, expected = (ANGLE_MUTATION, ANGLE_ERROR) if args.training else (MUTATIONS, EXPECTED)
    if args.mutation:
        with bc.mutated_frontend(*mutation) as frontend:
            try:
                execute(args, frontend)
            except AssertionError as exc:
                if str(exc) != "Error: " + expected:
                    raise
                print("已拦截", exc)
    else:
        execute(args)


if __name__ == "__main__":
    main()
