"""给隔离样例第 4 镜制作一版轻微移色、台词延迟的可辨对照。仅使用本地文件。"""
from desktop_audio_sample import _sample
from desktop_workspace_browser_check import bc, ff


def seed_review(token, pid, eid, rows, admin):
    import jobfiles
    from repositories.jobs import jobs

    sid, previous = rows[3]
    _, source_dir = jobfiles.ensure_dirs(previous)
    jid = jobs.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid, "rework_of_job_id": previous,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": "mock", "model_code": "台词试配", "adapter_version": "mock",
        "prompt_snapshot": "逆光回眸 · 对照", "params": {}, "input_refs": [], "created_by": admin,
    })["id"]
    assert jobs.claim_next("review-test", 60)["id"] == jid
    inputs, outputs = jobfiles.ensure_dirs(jid)
    voice = inputs / "delayed.wav"
    voice.write_bytes(_sample("b", 2.56, 440).getvalue())
    target = outputs / "dub.mp4"
    ff("-i", source_dir / f"{previous}.mp4", "-i", voice, "-map", "0:v", "-map", "1:a",
       "-vf", "eq=saturation=0.65", "-af", "adelay=240:all=1,apad", "-shortest", "-c:v", "libx264",
       "-preset", "fast", "-crf", 16, "-pix_fmt", "yuv420p", "-c:a", "aac", target)
    jobs.succeed(jid, "review-test", "", [jobfiles.relative(target)], 10)
    version = bc.api(f"/api/jobs/{jid}/review", token)["base_version"]
    url = f"/api/jobs/{jid}/review-issues"
    base = {"base_version": version, "artifact_index": 0}
    pin = bc.api(url, token, "POST", dict(base, start_ms=1970, x=.53, y=.42, note="回眸时核对发饰高光"))["items"][0]
    sync = bc.api(url, token, "POST", dict(base, start_ms=420, end_ms=820, subject="sync",
                                          note="示例 · 台词延迟 240 毫秒，核对回眸节拍"))
    cue = next(r for r in sync["items"] if r["subject"] == "sync")
    rows[3] = (sid, jid)
    return {"primary": jid, "secondary": previous, "pin": pin["id"], "cue": cue["id"]}
