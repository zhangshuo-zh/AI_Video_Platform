"""Isolated checkpoint fixtures shared by desktop Chromium and Safari. No GPU needed."""
import json
import os
import shutil
from pathlib import Path

from desktop_workspace_browser_check import bc

TRAINING = ("dataset", "diagnosis", "compare", "review", "library", "draft")
MUTATIONS = {
    "locate": (("js/views/models/training-prop-locate.js", "const usable=result.status==='review'&&Boolean(mask);",
                "const usable=Boolean(mask);"), "证据不足时即使返回蒙版也不能下载"),
    "angle": (("js/views/models/training-results.js", "const index=c?.samples?view:0;", "const index=0;"),
              "侧身必须读取当前检查点的第二组对照"),
    "repair": (("js/views/models/training-repair-canvas.js", "drawRepairCrop(after,images[1],rect);",
                "drawRepairCrop(after,images[0],rect);"), "修后画面必须读取当前修后图"),
}
ANGLE_MUTATION, ANGLE_ERROR = MUTATIONS[os.getenv("FV_TRAINING_MUTATION", "angle")]


def training_probe():
    video = ""
    if os.getenv("FV_TEST_MOTION_VIDEO") == "1":
        import base64
        import subprocess
        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=green:s=320x256:r=16",
            "-frames:v", "12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags",
            "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"], timeout=20)
        video = "window.trainingVideo=" + json.dumps(base64.b64encode(data).decode("ascii")) + ";"
    return (video + "\nwindow.prepParts=" + json.dumps(TRAINING) + ";\n"
            + Path(__file__).with_name("desktop_training_probe.js").read_text())


def seed_training(token, pid, eid, rows):
    from PIL import Image
    import jobfiles
    import config
    from db import get_conn
    from repositories.content import assets
    from repositories.jobs import jobs
    from repositories.engine_instances import engine_instances
    from services.training_pkg import checkpoints, lora_audit
    from services.training_pkg.lora_compare import output_names
    from services.training_pkg.lora_training import BASES

    node_file = config.DB_PATH.parent / "training-cloud.json"
    assert config.DB_PATH.resolve().is_relative_to(bc.mc.TMP.resolve()) and not node_file.exists()
    node_file.write_text(json.dumps(dict(profile="fixture", user="test", host="offline.invalid", port=22,
        python="/bin/python", root="/srv/shared", hourly_micros=1580000, base_sha="1"*64)))
    node_file.chmod(0o600)
    uid = bc.mc._admin_id()
    node = engine_instances.create(dict(engine_code="comfyui", endpoint="http://127.0.0.1:18257",
        display_name="训练室 · 测试实例", cloud_provider="local", enabled=1))["id"]
    sources = [bc.mc.TMP / f"files/shots/{pid}/frame-{i}.png" for i in range(6)]
    label = "岑听澜"
    roles = ["正面", "侧身", "表情", "全身", "背面", "道具"]
    if os.environ.get("FV_TRAINING_SAMPLES"):
        folder = Path(os.environ["FV_TRAINING_SAMPLES"])
        sources = sorted(folder.glob("*.png"))[:10]
        label = folder.name
        roles = [x.stem.partition("-")[2] or "原图" for x in sources]
        assert len(sources) >= 5
        with get_conn() as c:
            c.execute("UPDATE project SET name=? WHERE id=?", ("训练回归 · 隔离样例", pid))
    aid = assets.create(pid, "character", label, "", "", [])["id"]
    atlas = os.getenv("FV_TEST_PROP_ATLAS")
    if atlas:
        from services.training_pkg import prop_atlas
        title, proof, payload = prop_atlas.normalize(Path(atlas).read_bytes())
        with get_conn() as c:
            prop_atlas.repo.add(c, pid, aid, title, proof, payload, None)
    paths = [f"{aid}/ref{i}.png" for i in range(len(sources))]
    for i, (path, source) in enumerate(zip(paths, sources)):
        dest = bc.mc.TMP / "files" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as ref:
            if min(ref.size) < 256:
                Image.new("RGB", (320, 320), (35+i*10, 67, 128+i)).save(dest)
            else:
                shutil.copyfile(source, dest)
    with get_conn() as c:
        c.execute("UPDATE asset SET ref_images=?, image_purposes=? WHERE id=?",
                  (json.dumps(paths), json.dumps(dict(zip(paths, roles))), aid))
    common = dict(project_id=pid, execution_mode="local", capability="image", kind="image",
                  model_code="sdxl", created_by=uid)
    plan = dict(name=label, base="noobai-xl", steps=300, rank=8, resolution=512, save_every=100,
                seed=42, lr=0.0001, samples=[dict(asset=aid, ref=p, caption=label, repeat=1) for p in paths[3:]])
    adaptive = jobs.create(dict(common, execution_mode="cloud", provider_code="sd-scripts",
                                prompt_snapshot="强度复测", params=dict(plan=dict(plan, save_every=200))))["id"]
    local_id = jobs.create(dict(common, provider_code="sd-scripts", prompt_snapshot=label, params=dict(plan=plan)))["id"]
    jid = jobs.create(dict(common, execution_mode="cloud", provider_code="sd-scripts",
                           prompt_snapshot=label, params=dict(plan=plan)))["id"]
    meter = dict(lora_sha256="c"*64, checkpoints={"100": "a"*64, "200": "b"*64},
                 mps_driver_peak_bytes=8170831872, child_peak_rss_sampled_kb=5242880)
    with get_conn() as c:
        c.execute("UPDATE job SET status='succeeded', resources_json=?,elapsed_ms=905000 WHERE id=?",
                  (json.dumps(dict(mps_driver_peak_bytes=8170831872)), local_id))
        meter["cloud_run"] = dict(profile="fixture", hourly_micros=1580000, seconds=450, cost_micros=197500,
            gap_seconds=2, render=dict(seconds=68, reserved_mib=7800), train=dict(device=dict(name="CUDA 测试节点"),
            seconds=380, peak_mib=6100, rows=[dict(step=s, seconds=s+75, peak_mib=6100) for s in [100, 200, 300]]))
        c.execute("UPDATE job SET status='succeeded', resources_json=?,elapsed_ms=450000 WHERE id=?",
                  (json.dumps(meter), jid))
    cids = []
    for step, digest in [(100, "a"*64), (200, "b"*64), (0, "c"*64)]:
        samples = [dict(asset=aid, caption=label+" · "+v, ref=paths[i]) for i, v in enumerate(lora_audit.VIEWS)]
        spec = dict(model="f"*64, samples=samples)
        cid = jobs.create(dict(common, provider_code="lora-compare", source_version=checkpoints.source(jid, digest, step),
                               params=dict(audit=dict(spec=spec))))["id"]
        cids.append(cid)
        report_rows = [dict(view=v, dimensions=dict.fromkeys(lora_audit.FIELDS, "match"),
                            train_mae=30, other_mae=22, pair_mae=15) for v in lora_audit.VIEWS]
        if step == 100:
            report_rows[1]["dimensions"]["prop"] = "mismatch"
        # Every tier, metric, comparison and verdict in this fixture is simulated.
        report = dict(version=1, model="测试", rows=report_rows, flags=lora_audit.flags(report_rows, True))
        results = []
        _, folder = jobfiles.ensure_dirs(cid)
        for i, name in enumerate(output_names(True)):
            dest = folder / (name + ".png")
            shutil.copyfile(sources[(i + (step // 100 if i % 2 else 0)) % len(sources)], dest)
            results.append(jobfiles.relative(dest))
        with get_conn() as c:
            c.execute("UPDATE job SET status='succeeded',resources_json=?,result_paths_json=? WHERE id=?",
                      (json.dumps(dict(audit=report)), json.dumps(results), cid))
            c.execute("""INSERT INTO training_review(job_id,checkpoint_step,digest,name,actor,comparison_job_id,tier,release_job_id)
                         VALUES(?,?,?,?,?,?,?,?)""",
                      (jid, step, digest, f"studio-{step}.safetensors", uid, cid,
                       "trial" if step else "release", None if step else cid))
    seed_grid(adaptive, common, sources, samples, meter)
    return dict(aid=aid, atlas=bool(atlas), adaptive=adaptive, jid=jid, cids=cids, count=len(paths), node=node, checkpoint=BASES[plan["base"]])


def seed_grid(jid, common, sources, samples, meter):
    """Simulate both seeds for the opt-in mode. No weights, remote or inference."""
    from db import get_conn
    import jobfiles
    from repositories.jobs import jobs
    from services.training_pkg import checkpoints, lora_audit as audit, strength_grid as grid, strength_review

    hashes = dict(lora_sha256="d"*64, checkpoints={"200": "e"*64},
                  cloud_run=dict(meter["cloud_run"], adaptive=True, seconds=540, cost_micros=237000))
    _, folder = jobfiles.ensure_dirs(jid)
    paths = ["unavailable", "unavailable"]
    index = {}
    for i, (name, _) in enumerate(grid.manifest(42, True)):
        index[name] = len(paths)
        shutil.copyfile(sources[i % len(sources)], folder / name)
        paths.append(jobfiles.relative(folder / name))
    with get_conn() as c:
        c.execute("UPDATE job SET status='succeeded',resources_json=?,result_paths_json=? WHERE id=?",
                  (json.dumps(hashes), json.dumps(paths), jid))
    for step, digest in [(200, "e"*64), (0, "d"*64)]:
        spec = dict(model="f"*64, samples=samples)
        cid = jobs.create(dict(common, provider_code="lora-compare", source_version=checkpoints.source(jid, digest, step),
                               params=dict(audit=dict(spec=spec))))["id"]
        levels = []
        for pct in grid.LEVELS:
            trials = []
            for seed in [0, 3]:
                rows = [dict(view=v, dimensions=dict.fromkeys(audit.FIELDS, "match"),
                             train_mae=26, other_mae=22, pair_mae=15) for v in audit.VIEWS]
                if seed and pct != 65:
                    rows[1]["dimensions"]["prop"] = "mismatch"
                indices = [[index[grid.name(0, 0, i)], index[grid.name(step or 300, pct, i)]]
                           for i in range(seed, seed+3)]
                trials.append(dict(version=1, model="测试", rows=rows, flags=audit.flags(rows, True),
                                   indices=indices, seeds=grid.seeds(42, True)[seed:seed+3]))
            levels.append(strength_review.summarize(pct, trials, [21, 23, 17], True))
        report = dict(levels[-1]["trials"][0], grid=strength_review.advise(levels), flags=levels[-1]["risks"])
        paths = [jobfiles.relative(folder / name) for i in range(3)
                 for name in (grid.name(0, 0, i), grid.name(step or 300, 80, i))]
        with get_conn() as c:
            c.execute("UPDATE job SET status='succeeded',resources_json=?,result_paths_json=? WHERE id=?",
                      (json.dumps(dict(audit=report)), json.dumps(paths), cid))
