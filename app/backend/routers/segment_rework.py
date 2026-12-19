"""精确帧区间返工。生成短片与发布整镜是两次显式操作。"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Path, Query

from deps import require_permission
from schemas.segment_rework import MAX_ID, MotionClipIn, ContinuityTarget, SegmentRange, SegmentReplacement, SegmentTarget
from services import segment_rework
from services.production_pkg import motion_clips

router = APIRouter(prefix="/api/shots/{shot_id}/segment-rework", tags=["segment-rework"],
                   dependencies=[Depends(require_permission("job:read"))])
ShotId = Annotated[int, Path(ge=1, le=MAX_ID)]


@router.get("")
def describe_segment(shot_id: ShotId, target: Annotated[SegmentTarget, Query()],
                     user=Depends(require_permission("job:submit"))) -> dict:
    return segment_rework.describe(shot_id, target, user)


@router.post("/continuity")
def check_continuity(shot_id: ShotId, body: ContinuityTarget,
                     user=Depends(require_permission("job:submit"))) -> dict:
    from shot_continuity import recheck
    return recheck(shot_id, body, user)


@router.post("/anchors")
def extract_segment_anchors(shot_id: ShotId, body: SegmentRange,
                            user=Depends(require_permission("job:submit"))) -> dict:
    return segment_rework.anchors(shot_id, body, user)


@router.get("/tasks")
def splice_tasks(shot_id: ShotId, user=Depends(require_permission("job:submit"))) -> dict:
    return segment_rework.tasks(shot_id, user)


@router.post("/replace", status_code=202)
def replace_segment(shot_id: ShotId, body: Annotated[SegmentReplacement, Form(media_type="multipart/form-data")],
                    user=Depends(require_permission("job:submit"))) -> dict:
    return segment_rework.replace(shot_id, body, user)


@router.get("/motions")
def list_motions(shot_id: ShotId, before: int = Query(default=MAX_ID, ge=1, le=MAX_ID),
                 code: str = Query(default="", max_length=20), user=Depends(require_permission("project:read"))):
    return motion_clips.listing(shot_id, before, code, user)


@router.get("/motions/{clip_id}/source")
def motion_source(shot_id: ShotId, clip_id: ShotId, user=Depends(require_permission("project:read"))):
    from fastapi.responses import FileResponse
    return FileResponse(motion_clips.source_file(shot_id, clip_id, user), media_type="video/mp4",
                        headers={"Cache-Control": "private, no-store"})


@router.post("/motions")
def save_motion(shot_id: ShotId, body: MotionClipIn, user=Depends(require_permission("job:submit"))):
    return motion_clips.save(shot_id, body, user)


@router.delete("/motions/{clip_id}")
def remove_motion(shot_id: ShotId, clip_id: ShotId, user=Depends(require_permission("job:submit"))):
    return motion_clips.remove(shot_id, clip_id, user)
