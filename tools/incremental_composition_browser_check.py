"""《雨夜旧码头》固定十镜与四轨。重复建立原版，交替实测全量和局部合成。"""
import argparse
import json
import math
import re
import shutil
import statistics
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path

import production_browser_check as bc
from journey_delivery import compare_rain_delivery, file_digest

CHANGED = [6, 7, 8, 10]
MUTATIONS = {
    "shots": ("report.encoded.map(n =>", "report.reused.map(n =>", "局部编码镜号"),
    "jump": ("item.shot.seq === Number(button.dataset.renderShot)", "item.shot.seq === 1", "返工镜点击定位"),
}


def seed(token, rain):
    import jobfiles
    from composition import validators
    from fastapi import UploadFile
    from repositories.audio import clips
    from repositories.jobs import jobs
    from repositories.users import users
    from services.jobs_pkg.media_import import import_shot_media
    from tests.test_composition import _approve

    def create(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    uid = bc.mc._admin_id()
    pid = create("/api/projects", name="雨夜旧码头")
    eid = create(f"/api/projects/{pid}/episodes", title="雨夜接头")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    media = rain / "production-tour-20261216/media"
    selects = rain / "rain-repair-20261216/selects"

    def take(sid, path):
        with path.open("rb") as source:
            file = UploadFile(file=source, filename=path.name, size=path.stat().st_size)
            jid = import_shot_media(sid, file, 1, None, users.get_by_id(uid))["job_id"]
        _approve(jobs.get(jid), pid, uid)
        return jid

    before, after = {}, {}
    for n in range(1, 11):
        sid = create(f"/api/episodes/{eid}/shots", summary=f"镜头 {n}", duration=4)
        name = f"{n:02}.mp4"
        before[sid] = take(sid, media / name)
        after[sid] = take(sid, selects / name) if n in CHANGED else before[sid]
    for n, item, kind in [(8, "08_000", "dialogue"), (4, "04_000", "dialogue"),
                          (None, "music", "music"), (None, "sfx", "sfx")]:
        shot = list(before)[n-1] if n else None
        _, dest = jobfiles.ensure_dirs(before[shot] if shot else next(iter(before.values())))
        target = dest / f"{item}.wav"
        shutil.copyfile(media / target.name, target)
        audio = clips.create(project_id=pid, episode_id=eid, shot_id=shot, kind=kind, speaker="", text=item, created_by=uid)
        clips.finish(audio["id"], status="ready", path=jobfiles.relative(target),
                     duration_ms=validators.inspect(target)["duration_ms"])
    return (pid, eid, uid), before, after


def measure(context, sources, enabled):
    import jobfiles
    import worker
    from composition import incremental, service
    from repositories.jobs import jobs

    original = incremental.COMPOSE_INCREMENTAL
    incremental.COMPOSE_INCREMENTAL = enabled
    try:
        start = time.perf_counter()
        comp = service.create(*context, shot_jobs=sources,
                              params={"fps": 16, "width": 640, "height": 352, "bgm_ducking": True,
                                      "audio_gains_db": {"dialogue": 2, "music": -3, "narration": 0}})
        run = time.perf_counter()
        assert worker.run_once("incremental-check") == comp["job_id"]
        stop = time.perf_counter()
    finally:
        incremental.COMPOSE_INCREMENTAL = original
    d = service.view(comp["id"])
    assert d["status"] == "succeeded", d["error_message"]
    assert d["audio_count"] == 4
    extra = json.loads(jobs.get(d["job_id"])["resources_json"])
    report = d["render"]
    row = {"version": d["version"], "requested": "incremental" if enabled else "full", "render": report,
           "job_ms": round((stop - run) * 1000, 2), "processing_ms": extra["wall_ms"],
           "total_ms": round((stop - start) * 1000, 2), "child_cpu_ms": extra["child_cpu_ms"],
           "bytes": d["bytes"], "sha256": d["sha256"]}
    print(json.dumps(row, ensure_ascii=False), flush=True)
    return row, d, jobfiles.resolve_artifact(d["output_path"])


def quality(path, detail, sources):
    """按投影片本身的缩放与帧率处理送入编码器的参考画面，逐帧比较。"""
    from composition.encoding import video_filters
    from config import FFMPEG_BIN

    result = {}
    all_ssim, all_mse = [], []
    params = detail["params"]
    for shot in detail["timeline"]["shots"]:
        seq = shot["seq"]
        if seq not in CHANGED:
            continue
        target = sources / f"{seq:02d}.mp4"
        assert file_digest(target) == shot["video"]["sha256"]
        fps = params["fps"]
        first = round(shot["start_ms"] * fps / 1000)
        count = round(shot["duration_ms"] * fps / 1000)
        filters = video_filters(shot, params["width"], params["height"], float(fps))
        graph = (f"[0:v]trim=start_frame={first}:end_frame={first+count},setpts=PTS-STARTPTS[out];"
                 f"[1:v]{filters}[ref];[out][ref]")
        values = []
        for metric, pattern in (("ssim", rb"All:([0-9.]+)"), ("psnr", rb"mse_avg:([0-9.]+)")):
            stdout = subprocess.check_output([
                FFMPEG_BIN, "-v", "error", "-xerror", "-i", str(path), "-i", str(target),
                "-filter_complex", graph + f"{metric}=shortest=1:stats_file=-", "-f", "null", "-"])
            scores = [float(x) for x in re.findall(pattern, stdout)]
            assert len(scores) == count, (seq, metric, len(scores), count)
            values.append(scores)
        ssim, mse = values
        all_ssim.extend(ssim)
        all_mse.extend(mse)
        result[str(seq)] = {"frames": count, "ssim": statistics.mean(ssim),
                            "psnr_db": 10 * math.log10(255**2 / statistics.mean(mse))}
    assert len(all_ssim) == 276
    return {"shots": result, "ssim": statistics.mean(all_ssim),
            "psnr_db": 10 * math.log10(255**2 / statistics.mean(all_mse))}


def run(c, token, rain, out, rounds):
    context, before, after = seed(token, rain)
    samples = []
    versions = {}
    # 首次加载素材和缓存预热不计入返工。两个分支都执行真实 Worker。
    for enabled in [False, True]:
        measure(context, before, False)
        measure(context, after, enabled)
    for i in range(rounds):
        for enabled in ([False, True] if i % 2 == 0 else [True, False]):
            # 每个计时样本前先形成原版，防止把零变化误当四镜返工。
            base, first, video = measure(context, before, False)
            if not samples:
                shutil.copyfile(video, out / "review.mp4")
            assert file_digest(out / "review.mp4") == base["sha256"]
            metrics, d, video = measure(context, after, enabled)
            if enabled:
                assert d["render"]["mode"] == "incremental", d["render"]
                assert d["render"]["base_id"] == first["id"]
                assert d["render"]["encoded"] == CHANGED and d["render"]["audio"] == "copy", d["render"]
            else:
                assert d["render"]["mode"] == "full"
            name = "delivery" if enabled else "full"
            if not i:
                shutil.copyfile(video, out / f"{name}.mp4")
            assert file_digest(out / f"{name}.mp4") == d["sha256"]
            versions[name] = d
            samples.append(metrics)
    summary = {}
    for mode in ("full", "incremental"):
        rows = [s for s in samples if s["requested"] == mode]
        summary[mode] = {k: statistics.median(r[k] for r in rows)
                         for k in ("job_ms", "processing_ms", "total_ms", "child_cpu_ms", "bytes")}
    proof = {name: compare_rain_delivery(out, d, CHANGED, stem=name) for name, d in versions.items()}
    assert not any(s["changed"] for s in proof["delivery"]["shots"] if not s["replaced"])
    scores = {name: quality(out / f"{name}.mp4", d, rain / "rain-repair-20261216/selects")
              for name, d in versions.items()}
    data = {"rounds": rounds, "summary": summary, "samples": samples, "proof": proof, "quality": scores}
    (out / "benchmark.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print("中位数", summary, flush=True)
    check_view(c, out, versions)


def check_view(c, out, versions):
    bc.mc.go(c, bc.BASE + "/#composition")
    for name in ("full", "delivery"):
        d = versions[name]
        button = f'[data-open-comp="{d["id"]}"]'
        assert bc.wait_for(c, f"visible(q('{button}'))")
        c.eval(f"q('{button}').click()")
        mode = d["render"]["mode"]
        assert bc.wait_for(c, f"""q('[data-composition-id]')?.dataset.compositionId==='{d["id"]}'
            && q('[data-render-mode]')?.dataset.renderMode==='{mode}' && q('.cp-video')?.readyState>=2""")
        if name == "full":
            assert not c.eval("q('[data-render-shot]')")
            continue
        assert c.eval("qa('[data-render-shot]').map(b=>+b.dataset.renderShot)") == CHANGED, "局部编码镜号"
        text = c.eval("q('[data-render-mode]').innerText")
        assert "重新编码 4 镜" in text and "的 6 镜" in text and "沿用原音轨" in text
        for seq, frame in ((7, 422), (8, 487), (10, 617), (6, 341)):
            c.eval(f"""q('[data-render-shot="{seq}"]').click()""")
            assert bc.wait_for(c, f"""!q('.cp-video').seeking && q('.cp-video').readyState>=2
                && Math.floor(q('.cp-video').currentTime * 16)==={frame}"""), "返工镜点击定位"
        for width in (1440, 390):
            bc.viewport(c, width, 960)
            c.eval("q('[data-render-mode]').scrollIntoView({block:'center'})")
            assert bc.wait_for(c, "q('[data-render-mode]').getBoundingClientRect().right<=innerWidth+1"
                               " && q('[data-render-mode]').scrollWidth<=q('[data-render-mode]').clientWidth+1")
            bc.capture(c, out, f"render-{width}")
        assert not c.eval("window.__errs")
    print("通过 · 两种合成方式、镜号、音轨、定位与窄屏")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rain", type=Path, default=Path("deliverables"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()) or args.rounds < 1:
        parser.error("请使用空目录，轮数至少为 1")
    mutation = MUTATIONS.get(args.mutation)
    patch = bc.mutated_frontend("js/composition-playback.js", *mutation[:2]) if mutation else nullcontext()
    with patch as frontend, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (browser, token):
        try:
            run(browser, token, args.rain, args.output, args.rounds)
        except AssertionError as exc:
            if not mutation or str(exc) != mutation[2]:
                raise
            print("已捕获变异", mutation[2])
        else:
            assert not mutation, "变异未被拦截"
