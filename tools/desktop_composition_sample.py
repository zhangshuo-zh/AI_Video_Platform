"""隔离库，基版六镜，给第四镜做等长调色替换。复用 D2 音频夹具与真实 Worker。"""
import json
import os
import shutil
import time
from pathlib import Path

from desktop_audio_sample import seed_audio
from desktop_workspace_browser_check import bc, ff

PARTS = ("assembly", "levels", "subtitles", "estimate", "receipt", "signoff", "deliver")


def seed_cut(token, pid, eid, rows, *, with_subtitle=False):
    import jobfiles
    import worker
    from composition import service
    from repositories.content import assets
    from repositories.jobs import jobs
    from tests.test_composition import _approve

    admin = bc.mc._admin_id()
    sid, old = rows[3]
    aid = assets.create(pid, "character", "岑听澜", "海岸", "回眸")["id"]
    bc.api(f"/api/shots/{sid}", token, "PATCH", {"expected_revision": 1, "asset_ids": [aid]})
    sounds = seed_audio(pid, eid, rows, aid, admin)
    for _, jid in rows:
        _approve(jobs.get(jid), pid, admin)
    audio = bc.api(f"/api/projects/{pid}/episodes/{eid}/audio/desk", token)
    mix = [{"clip_id": t["clip_id"], "revision": t["revision"], "enabled": t["clip_id"] != sounds["b"],
            "offset_ms": 0, "gain_db": -14 if t["kind"] == "music" else -2} for t in audio["tracks"]]
    bc.api(f"/api/projects/{pid}/episodes/{eid}/audio/mix", token, "PATCH", {"changes": mix})
    base = f"/api/projects/{pid}/compositions"
    results = []
    folder = os.getenv("FASTVIDEO_CUT_EVIDENCE")

    subtitle = None
    if with_subtitle:
        from tests.test_composition import _subtitle
        subtitle = _subtitle(pid, "1\n00:00:06,710 --> 00:00:09,180\n等一下，潮水的方向变了。\n")

    def render():
        payload = {"episode_id": eid, "fps": 24, "source_audio": "auto", "bgm_ducking": True,
                   "audio_gains_db": {"original": 0, "dialogue": 0, "narration": 0, "music": 0}}
        if subtitle:
            payload["sidecar_path"] = subtitle
        preview = bc.api(f"/api/projects/{pid}/composition-plan", token, "POST", payload)
        row = bc.api(base, token, "POST", dict(payload, expected_timeline=preview["digest"]))
        start = time.monotonic()
        assert worker.run_once("cut-desk-test") == row["job_id"]
        duration = time.monotonic() - start
        detail = service.view(row["id"])
        assert detail["status"] == "succeeded", detail["error_message"]
        info = {k: detail[k] for k in ("version", "duration_ms", "width", "height", "sha256", "bytes", "render")}
        info["worker_ms"] = round(duration * 1000)
        info["forecast"] = preview["render"]
        print(json.dumps(info, ensure_ascii=False), flush=True)
        results.append(info)
        if folder:
            dest = Path(folder)
            dest.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(jobfiles.resolve_artifact(detail["output_path"]), dest / f"v{row['version']}.mp4")
            (dest / "render.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
        return detail

    first = render()
    _, orig = jobfiles.ensure_dirs(old)
    jid = jobs.create({"project_id": pid, "episode_id": eid, "shot_id": sid, "capability": "video",
                       "kind": "video_local", "execution_mode": "local", "rework_of_job_id": old,
                       "provider_code": "mock", "model_code": "grade", "adapter_version": "mock",
                       "prompt_snapshot": "第四镜 · 海岸回眸调色", "params": {}, "input_refs": [], "created_by": admin})["id"]
    assert jobs.claim_next("desk-grade", 60)["id"] == jid
    _, outputs = jobfiles.ensure_dirs(jid)
    target = outputs / "grade.mp4"
    ff("-i", orig / f"{old}.mp4", "-vf", "eq=saturation=0.75", "-c:v", "libx264", "-preset", "fast",
       "-crf", 16, "-pix_fmt", "yuv420p", "-c:a", "copy", target)
    jobs.succeed(jid, "desk-grade", "", [jobfiles.relative(target)], 10)
    _approve(jobs.get(jid), pid, admin)
    revised = render()
    assert first["duration_ms"] == revised["duration_ms"]
    for report in (results[1]["render"], results[1]["forecast"]):
        assert report["encoded"] == [4] and report["reused"] == [1, 2, 3, 5, 6], report
    return {"pid": pid, "episode": eid, "sid": sid, "first": first["id"],
            "version": revised["id"], "job": revised["job_id"],
            "sounds": sounds}


def verify_saved(sample):
    import jobfiles
    import worker
    from composition import service

    third = service.list_for_project(sample["pid"], sample["episode"])[0]
    assert third["version"] == 3
    assert worker.run_once("desk-transition") == third["job_id"]
    result = service.view(third["id"])
    assert result["status"] == "succeeded", result["error_message"]
    assert result["render"]["mode"] == "full"
    assert abs(result["duration_ms"] - result["total_duration_ms"]) < 85
    print("叠化版", result["render"], result["duration_ms"], flush=True)
    if folder := os.getenv("FASTVIDEO_CUT_EVIDENCE"):
        from repositories.compositions import compositions

        shutil.copyfile(jobfiles.resolve_artifact(result["output_path"]), Path(folder) / "v3.mp4")
        frozen = json.loads(compositions.get(third["id"])["timeline_json"])
        assert "潮水的方向变了！" in frozen["draft_srt"]
        (Path(folder) / "v3.srt").write_text(frozen["draft_srt"], encoding="utf-8")


def verify_drag(browser, sample):
    """真实指针事件。拖动只改工作草稿，点还原则恢复原始入点。"""
    browser.eval("""(async()=>{
      const {renderView}=await import('/js/router.js');
      await renderView('composition',{sub:0,param:null});
      await until(()=>q('[data-sound]')&&!q('[data-film]').inert);
      q('[data-sound="'+window.prepArgs.sounds.a+'"]').click();
      await until(()=>q('[data-inspector] [name=offset]'));
    })()""")
    point = """(()=>{
        const clip=q('[data-sound][aria-pressed=true]');
        if (!clip) return null;
        clip.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
        const rect=clip.getBoundingClientRect();
        const x=rect.left+12, y=rect.top+10;
        return document.elementFromPoint(x,y)===clip?[x,y]:null;
    })()"""
    assert bc.wait_for(browser, "!!" + point), "平移手柄未就绪"
    browser.eval("new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))")
    x, y = browser.eval(point)
    for event, delta, buttons in [("mousePressed", 0, 1), ("mouseMoved", 32, 1), ("mouseReleased", 32, 0)]:
        browser.cmd("Input.dispatchMouseEvent", type=event, x=x+delta, y=y,
                    button="left", buttons=buttons, clickCount=1)
    assert browser.eval("!q('[data-pending]').hidden && q('[name=offset]').valueAsNumber>0"), (
        sample["sid"], browser.eval("window.__errs"))
    browser.eval("q('[data-revert]').click()")
    assert browser.eval("q('[data-pending]').hidden && q('[name=offset]').valueAsNumber===0")
