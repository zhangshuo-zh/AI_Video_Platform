"""字幕与音频中心共用工作版剪点。没有可用视频时明确标记计划时长。"""
from __future__ import annotations

import jobfiles
from composition import validators
from composition.timing import layout, trim_window
from repositories.jobs import jobs as job_repo


def working_timing(project_id: int, episode_id: int, shot_rows, *, use_video: bool = True):
    latest_videos = job_repo.working_videos(episode_id) if use_video else {}
    from services.artifact_state import load_artifact_states

    states = load_artifact_states(latest_videos.values(), project_id=project_id)
    timed: list[dict] = []
    for shot in shot_rows:
        sid = int(shot["id"])
        keys = shot.keys()
        raw_ms = max(100, int(round(float(shot["duration"] or 5.0) * 1000)))
        measured = False
        binding = None
        review_id = None
        video_job = latest_videos.get(sid)
        if video_job is not None:
            state = states[video_job["id"]]
            target = jobfiles.resolve_artifact(state.media_path) if state.usable and not state.block_reason else None
            if target is not None:
                try:
                    info = validators.inspect_bound(target, state.media_sha256 or "metadata")
                    if int(info.get("duration_ms") or 0) >= 100:
                        raw_ms = int(info["duration_ms"])
                        measured = True
                        review_id = state.binding.get("review_id")
                        binding = {"job_id": video_job["id"], "index": state.media_index, "version": state.version}
                except validators.MediaInvalid:
                    pass
        trim_in_ms = max(0, int(shot["trim_in_ms"] or 0)) if "trim_in_ms" in keys else 0
        trim_out_ms = max(0, int(shot["trim_out_ms"] or 0)) if "trim_out_ms" in keys else 0
        transition = str((shot["transition"] if "transition" in keys else "cut") or "cut")
        try:
            first, last = trim_window(trim_in_ms, trim_out_ms, raw_ms, strict=False)
        except ValueError as exc:
            raise ValueError(f"第 {shot['seq']} 镜的{exc}") from exc
        timed.append({"shot_id": sid, "seq": shot["seq"], "measured": measured, "summary": shot["summary"], "transition": transition,
                      "raw_duration_ms": raw_ms, "review_id": review_id,
                      "shot_revision": shot["revision"] if "revision" in keys else None,
                      "trim_out_ms": trim_out_ms,
                      "trim_in_ms": first, "binding": binding, "duration_ms": last - first})

    starts, total = layout(timed)
    for row in timed:
        row["start_ms"] = starts[row["shot_id"]]
    return timed, starts, total
