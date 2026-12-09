"""服务端续跑资产设定图。模型执行始终由现有 Job 队列处理。"""
from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException

from asset_reference_data import image_sha256, record_lineage
from access import ensure, ensure_asset
from config import FILES_DIR
from db import get_conn, transaction
from log import get_logger
from repositories.content import variants
from repositories.jobs import jobs
from repositories.jobs_parts.common import retry_reason
from repositories.users import users
from schemas.assets import (AssetGenIn, AssetGenerationBatchIn, AssetGenerationStepIn,
                            AssetGenerationStepOut, AssetImageImportIn)

from .generation import submit_generation
from .images import import_generated_image_tx

logger = get_logger(__name__)
_ACTIVE = {"queued", "starting", "running", "cancel_requested"}


def require_scope(project_id: int, asset_id: int, user, *, write: bool) -> sqlite3.Row:
    permissions = users.permissions_for(user)
    required = {"job:submit", "asset:write"} if write else {"job:read", "asset:read"}
    if not required <= permissions:
        raise HTTPException(403, detail="权限不足")
    ensure(user, project_id, "read")
    row = ensure_asset(asset_id, user, "write" if write else "read")
    if row["project_id"] not in (None, project_id):
        raise HTTPException(404, detail="资产不存在")
    return row


def _check_variant(asset_id: int, variant_id: int | None) -> None:
    if variant_id is not None:
        row = variants.get(variant_id)
        if row is None or row["asset_id"] != asset_id:
            raise HTTPException(404, detail="形态不存在")


def create_batch(project_id: int, asset_id: int, payload: AssetGenerationBatchIn,
                 user) -> list[AssetGenerationStepOut]:
    steps = payload.steps
    purposes = [step.purpose.strip() for step in steps]
    if any(not purpose for purpose in purposes) or len(set(purposes)) != len(purposes):
        raise HTTPException(422, detail="一套设定图中每个图片用途只能提交一次")
    if steps[0].depends_on_first:
        raise HTTPException(422, detail="首图不能依赖自身")
    if any(not step.image_prompt.strip() for step in steps):
        raise HTTPException(422, detail="图像提示词不能为空")
    if any(step.execution_mode == "cloud" and not step.user_confirmed_cloud for step in steps):
        raise HTTPException(422, detail="请先确认云端图像作业的费用")
    encoded = json.dumps(payload.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    with transaction() as conn:
        require_scope(project_id, asset_id, user, write=True)
        _check_variant(asset_id, payload.variant_id)
        existing = conn.execute(
            """SELECT * FROM asset_generation_batch WHERE project_id = ? AND request_key = ?""",
            (project_id, payload.request_key),
        ).fetchone()
        if existing is not None:
            if (existing["asset_id"] != asset_id or existing["created_by"] != user["id"]
                    or existing["request_json"] != encoded):
                raise HTTPException(409, detail="这次提交的批次标识已被占用")
            batch_id = existing["id"]
        else:
            batch_id = conn.execute(
                """INSERT INTO asset_generation_batch
                   (project_id, asset_id, variant_id, created_by, request_key, request_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (project_id, asset_id, payload.variant_id, user["id"], payload.request_key, encoded),
            ).lastrowid
            conn.executemany(
                """INSERT INTO asset_generation_step
                   (batch_id, position, purpose, label, depends_on_first, request_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [(batch_id, i, purpose, step.label.strip() or purpose, step.depends_on_first,
                  step.model_dump_json()) for i, (purpose, step) in enumerate(zip(purposes, steps))],
            )
            conn.execute(
                """UPDATE asset_generation_step SET status = 'superseded'
                   WHERE status = 'pending' AND job_id IS NULL AND id IN (
                       SELECT s.id FROM asset_generation_batch b
                       JOIN asset_generation_step matched ON matched.batch_id = b.id
                       JOIN asset_generation_step s ON s.batch_id = b.id
                       WHERE b.asset_id = ? AND b.variant_id IS ? AND b.id < ?
                         AND matched.status = 'pending' AND matched.job_id IS NULL
                         AND matched.purpose IN (SELECT purpose FROM asset_generation_step WHERE batch_id = ?)
                         AND (s.id = matched.id OR (matched.position = 0 AND s.depends_on_first = 1))
                   )""",
                (asset_id, payload.variant_id, batch_id, batch_id),
            )
        return _views(conn, "b.id = ?", (batch_id,))


_FROM = """
FROM asset_generation_step s
JOIN asset_generation_batch b ON b.id = s.batch_id
LEFT JOIN asset_generation_step lead ON lead.batch_id = b.id AND lead.position = 0
LEFT JOIN job j ON j.id = s.job_id
"""


def _views(conn: sqlite3.Connection, predicate: str, args: tuple) -> list[AssetGenerationStepOut]:
    rows = conn.execute(
        f"""SELECT s.*, b.variant_id, lead.status AS lead_status, j.status AS job_status,
                   j.execution_mode AS job_mode
            {_FROM}
            WHERE {predicate} ORDER BY b.id DESC, s.position""",
        args,
    ).fetchall()
    out = []
    for row in rows:
        status = row["status"]
        job_status = row["job_status"]
        error = row["error"]
        if status == "pending":
            if row["depends_on_first"] and row["lead_status"] != "imported":
                status = "blocked" if row["lead_status"] == "failed" else "waiting"
            elif job_status == "succeeded":
                status = "pending_import"
            elif job_status in _ACTIVE:
                status = job_status
            else:
                status = "waiting"
        retryable = status == "failed" and (not row["job_id"] or job_status == "succeeded"
                                          or (row["job_mode"] == "local" and job_status in ("failed", "cancelled")))
        out.append(AssetGenerationStepOut(
            id=row["id"], batch_id=row["batch_id"], variant_id=row["variant_id"],
            purpose=row["purpose"], label=row["label"], job_id=row["job_id"],
            status=status, error=error, retryable=retryable,
        ))
    return out


def list_steps(project_id: int, asset_id: int) -> list[AssetGenerationStepOut]:
    with get_conn() as conn:
        return _views(conn, """b.project_id = ? AND b.asset_id = ? AND
                (b.id IN (SELECT id FROM asset_generation_batch WHERE project_id = ? AND asset_id = ?
                          ORDER BY id DESC LIMIT 8)
                 OR EXISTS (SELECT 1 FROM asset_generation_step open_step
                            WHERE open_step.batch_id = b.id AND open_step.status IN ('pending', 'failed')))""",
                      (project_id, asset_id, project_id, asset_id))


def retry_step(project_id: int, asset_id: int, step_id: int, user) -> None:
    with transaction() as conn:
        require_scope(project_id, asset_id, user, write=True)
        step = conn.execute(
            f"""SELECT s.*, b.created_by, b.variant_id {_FROM}
                WHERE b.project_id = ? AND b.asset_id = ? AND s.id = ?""",
            (project_id, asset_id, step_id),
        ).fetchone()
        if step is None:
            raise HTTPException(404, detail="生成步骤不存在")
        _check_variant(asset_id, step["variant_id"])
        if step["status"] == "pending":
            return
        if step["status"] != "failed":
            raise HTTPException(409, detail="只有失败的生成步骤可重试")
        owner = users.get_by_id(step["created_by"]) if step["created_by"] else None
        if owner is None:
            raise HTTPException(409, detail="原提交人不可用，请重新发起生成")
        require_scope(project_id, asset_id, owner, write=True)
        job = jobs.get(step["job_id"]) if step["job_id"] else None
        if step["job_id"] and job is None:
            raise HTTPException(409, detail="关联作业已清理，请重新发起生成")
        if job is not None and job["status"] != "succeeded":
            if not job["superseded_by_job_id"]:
                reason = retry_reason(job, allow_cloud=False, allow_attention=False)
                if reason:
                    raise HTTPException(409, detail=reason)
                jobs.retry(job, user["id"])
        conn.execute("UPDATE asset_generation_step SET status = 'pending', error = '' WHERE id = ?", (step_id,))


@contextmanager
def _tick_lock() -> Iterator[bool]:
    # 跨 Worker 串行化占位、派单及导入。进程退出即释放，无需回收数据库租约。
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(FILES_DIR / ".asset-generation.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def complete_generation_step(conn, step_id: int | None, path: str) -> None:
    if step_id is None:
        return
    step = conn.execute(
        """SELECT s.position, s.batch_id, b.asset_id, b.variant_id
           FROM asset_generation_step s JOIN asset_generation_batch b ON b.id = s.batch_id
           WHERE s.id = ? AND s.status = 'pending'""", (step_id,),
    ).fetchone()
    if step is None:
        raise HTTPException(409, detail="生成步骤已变更")
    # 并行生成的步骤可能在首图之前入槽，后完成的一方负责补齐血缘。
    lead = step["position"] == 0
    digest = image_sha256(path) if lead else None
    if lead and not digest:
        raise HTTPException(422, detail="无法读取批次首图以记录母图血缘")
    conn.execute(
        """UPDATE asset_generation_step SET status = 'imported', imported_path = ?, imported_sha256 = ?
           WHERE id = ?""", (path, digest, step_id),
    )
    if lead:
        children = conn.execute(
            """SELECT imported_path FROM asset_generation_step
               WHERE batch_id = ? AND position > 0 AND status = 'imported'""", (step["batch_id"],))
        parent = path
    else:
        first = conn.execute(
            """SELECT imported_path, imported_sha256 FROM asset_generation_step
               WHERE batch_id = ? AND position = 0""", (step["batch_id"],)).fetchone()
        parent = first["imported_path"]
        digest = first["imported_sha256"] or (image_sha256(parent) if parent else None)
        children = [(path,)]
    if digest:
        for (child,) in children:
            record_lineage(conn, step["asset_id"], step["variant_id"], child, parent, digest)


def _advance(step: sqlite3.Row) -> None:
    user = users.get_by_id(step["created_by"]) if step["created_by"] else None
    if user is None:
        raise HTTPException(403, detail="原提交人不可用")
    project_id, asset_id, variant_id = step["project_id"], step["asset_id"], step["variant_id"]
    asset = require_scope(project_id, asset_id, user, write=True)
    _check_variant(asset_id, variant_id)
    job_id = step["job_id"]
    if job_id is None:
        spec = AssetGenerationStepIn.model_validate_json(step["request_json"])
        params = {**spec.params, "image": step["lead_path"]} if step["depends_on_first"] else spec.params
        request = AssetGenIn(
            operation="asset_image", target_asset_id=asset_id, target_variant_id=variant_id,
            image_prompt=spec.image_prompt, execution_mode=spec.execution_mode,
            provider_code=spec.provider_code, model_code=spec.model_code, engine_instance_id=spec.engine_instance_id,
            params=params, estimate=spec.estimate, user_confirmed_cloud=spec.user_confirmed_cloud,
            idempotency_key=f"asset-generation-step:{uuid.uuid4().hex}",
        )
        # Job 与关联 ID 原子提交。崩溃恢复无需猜这一笔是否已派发。
        with transaction() as conn:
            # tick 取快照后可能创建了新批次，在派单事务的写锁内确认此步仍待提交。
            if conn.execute(
                "SELECT 1 FROM asset_generation_step WHERE id = ? AND status = 'pending' AND job_id IS NULL",
                (step["id"],),
            ).fetchone() is None:
                return
            job_id = submit_generation(project_id, request, user["id"])["job_id"]
            conn.execute("UPDATE asset_generation_step SET job_id = ? WHERE id = ?", (job_id, step["id"]))
        return
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(409, detail="关联作业已被清理")
    if job["superseded_by_job_id"]:
        with get_conn() as conn:
            conn.execute("UPDATE asset_generation_step SET job_id = ?, status = 'pending', error = '' WHERE id = ?",
                         (job["superseded_by_job_id"], step["id"]))
        return
    if job["status"] in _ACTIVE:
        return
    if job["status"] != "succeeded":
        raise HTTPException(409, detail=job["error_message"] or "生成作业未成功，请到生成中心查看")
    # 与其他批次共用调度锁。旧作业慢于新作业时，旧图留作候选，避免覆盖新图。
    with transaction() as conn:
        newer = conn.execute(
            """SELECT 1 FROM asset_generation_step s JOIN asset_generation_batch b ON b.id = s.batch_id
               WHERE b.asset_id = ? AND b.variant_id IS ? AND s.purpose = ? AND s.id > ?
                 AND s.status = 'imported' LIMIT 1""",
            (asset_id, variant_id, step["purpose"], step["id"]),
        ).fetchone()
        if newer:
            conn.execute(
                """UPDATE asset_generation_step SET status = 'superseded' WHERE batch_id = ?
                   AND (id = ? OR (? = 0 AND depends_on_first = 1 AND status != 'imported'))""",
                (step["batch_id"], step["id"], step["position"]),
            )
            return
    import_generated_image_tx(asset, AssetImageImportIn(
        job_id=job_id, variant_id=variant_id, replace_purpose=step["purpose"],
    ), generation_step_id=step["id"])


def tick(limit: int = 16) -> None:
    # 空队列不碰文件锁。进入后重新读取步骤，避免处理其他 Worker 已经推进的快照。
    selection = f"""SELECT s.*, b.project_id, b.asset_id, b.variant_id, b.created_by, lead.imported_path AS lead_path
                    {_FROM}
                    WHERE (s.status = 'pending' OR (s.status = 'failed' AND j.superseded_by_job_id IS NOT NULL))
                      AND (s.depends_on_first = 0 OR lead.status = 'imported')
                      AND (j.status IS NULL OR j.status NOT IN ('queued','starting','running','cancel_requested'))
                    ORDER BY s.id LIMIT ?"""
    with get_conn() as conn:
        due = conn.execute(selection, (1,)).fetchone()
    if due is None:
        return
    with _tick_lock() as acquired:
        if not acquired:
            return
        with get_conn() as conn:
            steps = conn.execute(selection, (limit,)).fetchall()
        for step in steps:
            try:
                _advance(step)
            except Exception as exc:
                from .policy import AssetGenInvalid, ImportUnusable, VariantMissing
                from services import JobInvalid, NoRoute
                detail: Any = exc.detail if isinstance(exc, HTTPException) else (
                    str(exc) if isinstance(exc, (AssetGenInvalid, ImportUnusable, VariantMissing, JobInvalid, NoRoute))
                    else "后台生成或入槽失败，请重试当前步骤")
                logger.warning("asset_generation_step_failed step=%s error=%s", step["id"], type(exc).__name__)
                with get_conn() as conn:
                    conn.execute("UPDATE asset_generation_step SET status = 'failed', error = ? WHERE id = ? AND status = ?",
                                 (str(detail)[:500], step["id"], step["status"]))
