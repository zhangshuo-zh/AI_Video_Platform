"""在已有作业行上读取结果与计费状态。项目 SQL 聚合由 jobs_parts.cost 同口径计算。"""
from collections.abc import Iterable, Mapping
from typing import Any
import sqlite3

JobRow = Mapping[str, Any] | sqlite3.Row


def job_amount(job: JobRow) -> int | None:
    """保留实际零元。金额缺失和币种不明都不能参加累计。"""
    actual = job["actual_cost_micros"]
    value = actual if actual is not None else job["cost_micros"]
    return int(value) if value is not None and (job["currency"] or "").strip() else None


def job_counts(jobs: Iterable[JobRow]) -> dict[str, int]:
    result = pending = unpriced = 0
    for job in jobs:
        result += job["status"] == "needs_attention"
        if job["execution_mode"] == "cloud":
            pending += job["billable_status"] == "pending_reconciliation"
            unpriced += job_amount(job) is None
    return {"result_attention": result, "pending_cloud": pending, "unpriced": unpriced}
