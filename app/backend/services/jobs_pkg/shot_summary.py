"""从按镜、按能力的聚合行构建分镜表摘要，只读取工作版视频和最新成功图像的签字。"""
import sqlite3

from schemas.content import ShotCapabilitySummary, ShotJobLatest, ShotJobPreview, ShotJobSummary
from ..artifact_state import load_artifact_states


def shot_media_states(rows: list[sqlite3.Row]) -> dict:
    # 聚合行的 status 属于最新尝试，可能与用于预览的最近成功作业不同。
    return load_artifact_states(
        {**dict(row), "id": row["media_id"], "status": "succeeded"}
        for row in rows if row["media_id"] is not None
    )


def shot_job_summaries(rows: list[sqlite3.Row], states: dict) -> dict[int, ShotJobSummary]:
    summaries: dict[int, ShotJobSummary] = {}
    for row in rows:
        sid, kind = row["shot_id"], row["capability"]
        if sid not in summaries:
            summaries[sid] = ShotJobSummary()
        summary = summaries[sid]
        summary.total += row["total"]
        summary.by_capability[kind] = ShotCapabilitySummary(
            id=row["latest_id"], status=row["status"], total=row["total"])
        if summary.latest is None or row["latest_id"] > summary.latest.id:
            summary.latest = ShotJobLatest(id=row["latest_id"], capability=kind, status=row["status"])

        # 展示工作版视频，缺少有效视频时才用最新成功的图像。作业状态仍取最新一次尝试。
        media_id = row["media_id"]
        if media_id is not None and (summary.preview is None or kind == "video"):
            state = states[media_id]
            index = state.media_index
            if index is not None and not state.block_reason:
                # 使用同一次媒体清单读取的版本，供播放器并行加载后复核。
                summary.preview = ShotJobPreview(
                    job_id=media_id, capability=kind, index=index, artifact_version=state.version
                )
    return summaries
