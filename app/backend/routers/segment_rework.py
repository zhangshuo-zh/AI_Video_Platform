"""精确帧区间返工。生成短片与发布整镜是两次显式操作。"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Path, Query

from deps import require_permission
from schemas.segment_rework import MAX_ID, SegmentRange, SegmentReplacement, SegmentTarget
from services import segment_rework

router = APIRouter(prefix="/api/shots/{shot_id}/segment-rework", tags=["segment-rework"],
                   dependencies=[Depends(require_permission("job:read"))])
ShotId = Annotated[int, Path(ge=1, le=MAX_ID)]


@router.get("")
def describe_segment(shot_id: ShotId, target: Annotated[SegmentTarget, Query()],
                     user=Depends(require_permission("job:submit"))) -> dict:
    return segment_rework.describe(shot_id, target, user)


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
