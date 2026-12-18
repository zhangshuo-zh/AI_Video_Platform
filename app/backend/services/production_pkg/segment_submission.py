"""局部生成只挂在分集下，确认拼接后才产生可审核的整镜。"""
import json

import access
from repositories.content import shots
from schemas.segment_rework import SegmentSource

from ..errors import JobInvalid
from .segment_source import Selection, validate_segment_source


def _scope(source: dict, project_id: int, episode_id: int, uid: int | None):
    if not uid or not episode_id:
        raise JobInvalid("局部返工需要登录并指定原片所在集")
    actor = access.recheck_permission(uid, "job:submit")
    access.recheck_permission(uid, "job:read")
    project = access.ensure_by("episode", episode_id, actor, "write", "创作单元")
    shot = shots.get(source["shot_id"])
    if (project["id"] != project_id or shot is None or shot["episode_id"] != episode_id
            or shot["revision"] != source["expected_revision"]):
        raise JobInvalid("镜头或所属集已变化，请回到原片重新选段")
    return actor


def prepare_segment(payload, uid: int | None) -> tuple[str, str]:
    source = payload.segment_source.model_dump()
    if payload.capability != "video" or payload.shot_id is not None or any((
            payload.rework_of_job_id, payload.rework_issue_id, payload.rework_issue_revision)):
        raise JobInvalid("局部片段只能作为分集视频提交，拼接前不能当作整镜返工")
    if not (payload.execution_mode and payload.provider_code and payload.model_code):
        raise JobInvalid("请明确选择支持首尾帧的模型")
    params = payload.params
    frames = params.get("frames")
    count = source["end_frame"] - source["start_frame"]
    if type(frames) is not int or not (0 < count <= frames <= count + 4):
        raise JobInvalid("生成帧数应覆盖所选区间，最多允许多生成 4 帧")
    if not all(isinstance(params.get(k), str) and params[k] for k in ("image", "last_frame_image")):
        raise JobInvalid("请使用从原片提取的首尾帧")
    actor = _scope(source, payload.project_id, payload.episode_id, uid)
    version, media = validate_segment_source(source, actor, params["image"], params["last_frame_image"])
    if any(params.get(key) != media[key] for key in ("width", "height")):
        raise JobInvalid("生成尺寸须与原视频一致")
    # 当前首尾帧模型 mlx-video 导出 16 fps，其他模型需明确传入帧率。
    fps = params.get("fps", 16 if payload.provider_code == "mlx-video" else None)
    if not isinstance(fps, (int, float)) or abs(fps - media["fps_num"] / media["fps_den"]) > 0.0001:
        raise JobInvalid("请选择与原片帧率相同的模型，或上传匹配的补拍片段")
    return json.dumps(source, sort_keys=True), version


def recheck_segment(row: dict, uid: int | None) -> None:
    """进入写事务后只复核可变业务数据，避免在写锁内解码视频。"""
    marker = SegmentSource.model_validate_json(row["segment_source_json"])
    actor = _scope(marker.model_dump(), row["project_id"], row["episode_id"], uid)
    current = Selection.load(marker.shot_id, marker, actor)
    if current.scope.version != row["source_version"]:
        raise JobInvalid("原片或镜头依据已变化，请重新提取首尾帧")
