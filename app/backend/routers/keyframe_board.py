"""分集关键帧设计，保存方案与导入切图分别确认。"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import ValidationError

from access import ensure_by
from deps import require_permission
from schemas.keyframe_board import BoardImport, KeyframeGuide
from services import keyframe_board

router = APIRouter(prefix="/api", tags=["content"])


@router.get("/episodes/{episode_id}/keyframe-guide")
def get_keyframe_guide(episode_id: int, user=Depends(require_permission("doc:read"))):
    ensure_by("episode", episode_id, user, "read", "创作单元")
    return keyframe_board.current_guide(episode_id)


@router.put("/episodes/{episode_id}/keyframe-guide")
def save_keyframe_guide(episode_id: int, payload: KeyframeGuide,
                        user=Depends(require_permission("doc:write"))):
    project = ensure_by("episode", episode_id, user, "write", "创作单元")
    return keyframe_board.save_guide(episode_id, payload, project["id"], user["id"])


@router.post("/episodes/{episode_id}/keyframe-board")
def import_keyframe_board(episode_id: int, plan: str = Form(..., max_length=100_000),
                          file: UploadFile = File(...), user=Depends(require_permission("doc:write"))):
    project = ensure_by("episode", episode_id, user, "write", "创作单元")
    try:
        board = BoardImport.model_validate_json(plan)
    except ValidationError as exc:
        raise HTTPException(422, "图板参数无效，请核对网格尺寸与镜头对应关系") from exc
    return keyframe_board.import_board(episode_id, board, file, project["id"], user["id"])
