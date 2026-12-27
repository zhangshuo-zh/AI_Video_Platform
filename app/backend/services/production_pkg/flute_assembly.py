"""将三段相邻状态过渡登记为一个新的待审镜头，不改写已有原片。"""
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fastapi import HTTPException

import access
import jobfiles
from composition.aac import AAC_ENCODER
from composition import validators
from config import FFMPEG_BIN, JOBS_DIR
from file_state import file_sha256
from repositories.jobs import jobs
from schemas.flute import FLUTE_STATES
from services.artifact_state import load_artifact_states
from services.jobs_pkg.local_results import register_local_result
from services.jobs_pkg.source import job_source_stale, shot_source_version
from services.production_pkg.flute import resolve
from services.production_pkg.shot_workflows import bindings


def _sources(project_id, sid, form, *, verify):
    shot, images, _ = bindings(project_id, sid)
    board = resolve(project_id, shot, form.style, images)
    if form.revision != shot["revision"] or form.version != board["version"] or len(board["images"]) != 4:
        raise HTTPException(409, "镜头或状态图已更新，请刷新并核对四张图")
    refs = [board["images"]["flute_" + key]["path"] for key in FLUTE_STATES]
    pending = []
    for pick in form.segments:
        job = jobs.get(pick.job_id)
        if (not job or job["project_id"] != project_id or job["episode_id"] != shot["episode_id"]
                or job["shot_id"] != sid or job["status"] != "succeeded" or job["capability"] != "video"
                or job["provider_code"] != "comfyui"):
            raise HTTPException(422, "请使用本镜的三条成功过渡视频")
        pending.append(job)
    states = load_artifact_states(pending, project_id=project_id, verify=verify)
    records = []
    for i, (pick, job) in enumerate(zip(form.segments, pending, strict=True)):
        state = states[pick.job_id]
        if (not state.usable or state.block_reason or state.version != pick.artifact_version
                or job_source_stale(job, shot, state=state)):
            raise HTTPException(409, "过渡视频、来源或审核状态已变，请重新核对")
        params = json.loads(job["params_json"])
        fps = 24 if form.style == "film" else 16
        if (params.get("image") != refs[i] or (params.get("last_frame_image") or None) !=
                (None if fps == 24 else refs[i+1]) or params.get("seed") != 121104
                or params.get("fps") != fps or params.get("frames") != fps + 1):
            raise HTTPException(422, f"第 {i+1} 段的状态图、种子或帧率与取笛方案不符")
        target = jobfiles.resolve_artifact(state.media_path)
        if not target:
            raise HTTPException(409, "源视频已移除")
        records.append(dict(job_id=pick.job_id, path=target, **state.binding))
    return shot_source_version(shot), shot["episode_id"], records


def _render(sources, output: Path, fps: int):
    # 每段含起止帧。先去掉前两段的公共末帧，保留第三段最终横持画面。
    args = [FFMPEG_BIN, "-nostdin", "-v", "error", "-xerror"]
    filters, inputs = [], []
    shape = None
    for i, entry in enumerate(sources):
        path = entry["path"]
        info = validators.inspect(path, timings=True)
        current = (info["width"], info["height"], info["has_audio"])
        if (info["video_codec"] != "h264" or info["frames"] != fps + 1 or abs((info["fps"] or 0) - fps) > .01
                or (shape and current != shape)):
            raise HTTPException(422, "请核对三段的画幅、帧数、编码和音轨是否一致")
        shape = current
        args.extend(["-protocol_whitelist", "file", "-f", "mov", "-i", str(path)])
        frames = fps + int(i == 2)
        filters.append(f"[{i}:v:0]trim=end_frame={frames},setpts=N/({fps}*TB),setsar=1[v{i}]")
        inputs.append(f"[v{i}]")
        if info["has_audio"]:
            filters.append(f"[{i}:a:0]aresample=48000,apad,atrim=duration={frames/fps:.8f},asetpts=N/SR/TB[a{i}]")
            inputs.append(f"[a{i}]")
    audio = bool(shape and shape[2])
    filters.append("".join(inputs) + f"concat=n=3:v=1:a={int(audio)}[v]" + ("[a]" if audio else ""))
    args.extend(["-filter_complex", ";".join(filters), "-map", "[v]"])
    if audio:
        args.extend(["-map", "[a]", *AAC_ENCODER])
    args.extend(["-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps),
                 "-movflags", "+faststart", str(output)])
    subprocess.run(args, check=True, timeout=90, capture_output=True)
    result = validators.inspect(output, timings=True)
    if result["frames"] != 3 * fps + 1 or result["has_audio"] != audio:
        raise HTTPException(422, "拼接后帧数或音轨不符，未登记候选")
    return {k: result[k] for k in ("width", "height", "duration_ms", "video_codec", "has_audio", "frames")}


def assemble(project_id, sid, form, user):
    source, episode_id, records = _sources(project_id, sid, form, verify=True)
    fps = 24 if form.style == "film" else 16

    def validate():
        actor = access.recheck_permission(user["id"], "job:submit")
        access.ensure(actor, project_id, "write")
        if _sources(project_id, sid, form, verify=False) != (source, episode_id, records):
            raise HTTPException(409, "过渡来源已更新，请重新核对")

    try:
        with TemporaryDirectory(dir=JOBS_DIR, prefix=".flute-") as folder:
            output = Path(folder) / "original.mp4"
            params = _render(records, output, fps)
            params.update(sha256=file_sha256(output), bytes=output.stat().st_size, filename="沈遥取笛-三段合片.mp4",
                          shot_revision=form.revision, flute=form.model_dump(), seed=121104, fps=fps)
            token = hashlib.sha256(form.model_dump_json().encode()).hexdigest()
            with register_local_result(project_id=project_id, uid=user["id"], capability="video",
                                       episode_id=episode_id, shot_id=sid, staged=output,
                                       params=params, key=f"flute:{sid}:{user['id']}:{token}", source_version=source,
                                       prompt_snapshot="沈遥 · 取笛 · 悬挂、握住、离扣、横持", validate=validate) as jid:
                return dict(job_id=jid, frames=params["frames"], has_audio=params["has_audio"])
    except (validators.MediaInvalid, subprocess.SubprocessError, OSError) as exc:
        raise HTTPException(422, "过渡视频不可读或拼接失败，请核对文件和 FFmpeg") from exc
