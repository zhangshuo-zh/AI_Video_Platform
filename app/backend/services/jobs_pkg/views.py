"""作业服务 views 域。"""
from datetime import datetime, timedelta
from fractions import Fraction
from typing import TypedDict
from sqlite3 import Row
from db import read_snapshot
from repositories.engine_instances import engine_instances
from repositories.jobs import clamp_limit
from models import JOB_STATUSES
from repositories.jobs import jobs as job_repo
import jobfiles
import lease_clock
import json
import config
from fastapi import HTTPException
from .errors import JobMissing
from .monitor import _seconds_since





def job_comfyui_workflow(job) -> dict:
    if job["provider_code"] not in ("comfyui", "comfy", "comfy-desktop"):
        raise HTTPException(status_code=422, detail="该作业不是 ComfyUI 引擎任务")

    jobs_dir = config.JOBS_DIR.resolve()
    try:
        path = (jobs_dir / str(job["id"]) / "outputs" /
                f"{job['id']}-comfyui-request.json").resolve()
        if path.is_relative_to(jobs_dir):
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("workflow"), dict):
                return {"job_id": job["id"], "has_live_file": True,
                        "endpoint": str(data.get("endpoint") or ""),
                        "workflow": data["workflow"]}
    except (OSError, ValueError, UnicodeError, RuntimeError):
        pass

    from runners_pkg.image import _comfyui_workflow_payload
    workflow = _comfyui_workflow_payload(job["prompt_snapshot"] or "",
                                         json_loads_dict(job["params_json"]))
    return {"job_id": job["id"], "has_live_file": False,
            "endpoint": "", "workflow": workflow}


def job_detail_view(job) -> dict:
    """详情视图：在 JobDetailOut 之外补日志静默与租约状态。

    这些是"现在动没动"的事实，不是新状态；所以不改 job 行，只随响应算一次。
    """
    from models import JobDetailOut

    log = jobfiles.stat_log(job["log_path"])
    out = JobDetailOut.from_row(job).model_dump()
    now = datetime.now()
    out.update({
        "lease_until": job["lease_until"],
        "lease_expired": job["status"] in ("starting", "running", "cancel_requested")
        and lease_clock.expired(job["lease_until"], job["lease_wall_snapshot"], job["lease_boot_id"],
                                job["lease_deadline"], now.strftime("%Y-%m-%d %H:%M:%S")),
        "log_silent_seconds": log["silent_seconds"],
        "log_size": log["size"],
        "running_seconds": _seconds_since(job["started_at"])
        if job["status"] in ("starting", "running", "cancel_requested") else None,
    })
    if out["engine_instance_id"] and job["started_at"] and job["finished_at"]:
        instance = engine_instances.instance(out["engine_instance_id"])
        if instance is not None and (instance["hourly_price_micros"] or 0) > 0:
            try:
                duration = datetime.fromisoformat(job["finished_at"]) - datetime.fromisoformat(job["started_at"])
            except (ValueError, TypeError):
                return out
            duration_us = max(0, duration // timedelta(microseconds=1))
            rate = instance["hourly_price_micros"]
            out.update(rental_cost_micros=round(Fraction(rate * duration_us, 3_600_000_000)),
                       rental_currency=instance["currency"], rental_gpu_name=instance["gpu_name"],
                       rental_hourly_price_micros=rate)
    return out





def retry_preview(job_id: int) -> dict:
    """重试前那一屏：继承什么、这一串已经计了多少、会不会再花一次钱。"""
    job = job_repo.get(job_id)
    if job is None:
        raise JobMissing("作业不存在")
    chain = job_repo.retry_chain(job_id)
    cloud = job["execution_mode"] == "cloud"
    rows = []
    total = 0
    pending = 0
    for row in chain:
        cost = row["cost_micros"] or 0
        total += int(cost)
        if row["billable_status"] == "pending_reconciliation":
            pending += 1
        rows.append({"id": row["id"], "status": row["status"],
                     "status_label": JOB_STATUSES.get(row["status"], row["status"]),
                     "attempt": int(row["attempt"] or 1), "cost_micros": int(cost),
                     "billable_status": row["billable_status"],
                     "created_at": row["created_at"]})
    submission_uncertain = False
    if job["provider_code"] == "comfyui":
        import jobfiles
        cur_row: Row | None = job
        seen_ids: set[int] = set()
        while cur_row is not None and int(cur_row["id"]) not in seen_ids:
            seen_ids.add(int(cur_row["id"]))
            pid = cur_row["provider_request_id"]
            if pid:
                break
            receipt_file = jobfiles.job_dir(int(cur_row["id"])) / "outputs" / f"{int(cur_row['id'])}-comfyui-receipt.json"
            receipt_data: dict = {}
            if receipt_file.is_file():
                try:
                    raw_r = json.loads(receipt_file.read_text("utf-8", "replace"))
                    if isinstance(raw_r, dict):
                        receipt_data = raw_r
                except (OSError, ValueError):
                    receipt_data = {}
            if receipt_data.get("error") == "comfyui_exec_error":
                break
            if receipt_data.get("prompt_id"):
                break
            if (receipt_data.get("submission_uncertain")
                    or receipt_data.get("error") in ("comfyui_submit_unconfirmed", "comfyui_no_prompt_id", "comfyui_submit_failed")
                    or cur_row["error_code"] in ("provider_comfyui_submit_failed", "provider_comfyui_no_prompt_id")):
                submission_uncertain = True
                break
            parent_id = cur_row["retry_of_job_id"] if "retry_of_job_id" in cur_row.keys() else None
            cur_row = job_repo.get(int(parent_id)) if parent_id is not None else None
    may_charge = cloud and job["unit_price_micros"] is not None
    warning = ""
    if may_charge:
        warning = ("云端重试会新建一条作业并重新走一次供应商调用；"
                   f"这一串目前已有 {pending} 笔待核对、合计 "
                   f"{total / 1_000_000:.2f} {job['currency'] or ''}。")
    elif cloud:
        warning = "这条云端作业没有计价快照；重试仍不会自动补价，请先核对。"
    else:
        warning = "本地重试不计费，但会再占一次本机队列。"
    if submission_uncertain:
        uncertain_tip = "上次 ComfyUI 提交未确认（引擎可能已接单但断连），请先核对 ComfyUI 队列确认无重复任务；确认重试将重新提交一次执行。"
        warning = f"{uncertain_tip} {warning}".strip()
    return {
        "job_id": job["id"], "execution_mode": job["execution_mode"],
        "provider_code": job["provider_code"], "model_code": job["model_code"],
        "prompt_preview": (job["prompt_snapshot"] or "")[:120],
        "params": json_loads_dict(job["params_json"]),
        "quantity": job["quantity"], "unit": job["unit"], "currency": job["currency"],
        "cost_micros": job["cost_micros"], "chain": rows,
        "chain_total_micros": total, "chain_pending": pending,
        "may_charge_again": bool(may_charge),
        "submission_uncertain": submission_uncertain,
        "warning": warning,
    }





def json_loads_dict(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class JobFilters(TypedDict):
    capability: str | None
    statuses: list[str] | None
    execution_mode: str | None
    keyword: str | None
    episode_id: int | None
    shot_id: int | None

def job_page(project_ids: list[int] | None, filters: JobFilters,
             limit: int, before_id: int | None,
             offset: int = 0,
             hide_superseded: bool = False) -> tuple[list[Row], int]:
    """分页列表与筛选总数共享同一个 WAL 读快照。"""
    if project_ids == []:
        return [], 0
    limit = clamp_limit(limit)
    offset = max(0, int(offset or 0))
    with read_snapshot() as conn:
        rows = job_repo.list(project_ids, limit=limit, before_id=before_id,
                             offset=offset, hide_superseded=hide_superseded,
                             conn=conn, **filters)
        if before_id is None and offset == 0 and len(rows) < limit:
            return rows, len(rows)
        total = job_repo.count_listed(project_ids, hide_superseded=hide_superseded,
                                      conn=conn, **filters)
    return rows, total
