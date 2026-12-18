"""画面接力和成片验收共同使用的文件选择规则。"""
from __future__ import annotations

from db import in_transaction
from repositories.jobs import jobs

from .artifact_state import ArtifactState, load_artifact_states


def input_media_path(job, binding: dict | None = None) -> str:
    """允许用唯一一件未审素材继续制作，已退回、签字失效或无法确定选件则停下。"""
    state = load_artifact_states([job], project_id=job["project_id"],
                                 verify=not in_transaction())[job["id"]]
    if not state.usable or state.block_reason:
        return ""
    if binding and (not state.approved or not binding.items() <= state.binding.items()):
        return ""
    return state.media_path


def shot_input(project_id: int, shot) -> tuple[str, str]:
    """手动操作与产线无上游时共用工作版视频、首帧、最新成功图的顺序。"""
    if "adopted_video_json" in shot.keys() and shot["adopted_video_json"]:
        from .jobs_pkg.source import job_source_stale

        selected = jobs.working_videos(shot["episode_id"]).get(shot["id"])
        if selected is None or selected["project_id"] != project_id or job_source_stale(selected, shot):
            return "", ""
        path = input_media_path(selected)
        return ("video", path) if path else ("", "")
    for kind in ("video", "image"):
        if kind == "image" and (frame := str(shot["first_frame_image"] or "").strip()):
            return kind, frame
        latest = jobs.list([project_id], episode_id=shot["episode_id"], shot_id=shot["id"],
                           capability=kind, status="succeeded", limit=1)
        if latest:
            # 已经有作业但选件失效时不擅自退回其他版本或图像。
            path = input_media_path(latest[0])
            return (kind, path) if path else ("", "")
    return "", ""


def matches_output(state: ArtifactState, composition) -> bool:
    """有合成记录时对照产出路径与内容。兼容尚未补齐媒体信息的旧行。"""
    return bool(state.usable and state.media_sha256
                and (not composition["output_path"] or composition["output_path"] == state.media_path)
                and (not composition["sha256"] or composition["sha256"] == state.media_sha256))
