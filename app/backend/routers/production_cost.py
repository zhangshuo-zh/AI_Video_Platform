"""本集制作成本与逐条外部推理回执。"""
from decimal import Decimal

from fastapi import APIRouter, Depends, Query

import access
from db import transaction
from deps import require_permission
from services import production_cost, production_receipts

router = APIRouter(prefix="/api/episodes/{episode_id}/production-cost", tags=["production"])


@router.get("")
def episode_cost(episode_id: int, composition_id: int | None = Query(None, gt=0),
                 hourly_rate: Decimal | None = Query(None, ge=0, le=1_000_000, decimal_places=6),
                 user=Depends(require_permission("job:read"))):
    project = access.ensure_by("episode", episode_id, user, "read", "集")
    return production_cost.calculate(project["id"], episode_id, composition_id, hourly_rate)


def _project(episode_id: int, uid: int) -> int:
    actor = access.recheck_permission(uid, "job:submit")
    access.recheck_permission(uid, "job:read")
    return access.ensure_by("episode", episode_id, actor, "write", "集")["id"]


@router.post("/receipts")
def import_receipts(episode_id: int, data: production_receipts.ReceiptImport,
                    user=Depends(require_permission("job:submit")),
                    _read=Depends(require_permission("job:read"))):
    with transaction():
        pid = _project(episode_id, user["id"])
        return production_receipts.register(pid, episode_id, data, user["id"])


@router.patch("/receipts/{receipt_id}")
def link_receipt(episode_id: int, receipt_id: int, data: production_receipts.ReceiptLink,
                 user=Depends(require_permission("job:submit")),
                 _read=Depends(require_permission("job:read"))):
    with transaction():
        pid = _project(episode_id, user["id"])
        return production_receipts.connect(pid, episode_id, receipt_id, data, user["id"])
