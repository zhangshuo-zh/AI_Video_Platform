"""按显式重试关系归类。统计和翻页在各自的读快照内使用同一组作业 ID。"""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal, get_args

import job_state

RecoveryFilter = Literal["failed", "attention", "retrying", "recovered", "cancelled", "history", "unverified"]


@dataclass
class Recovery:
    ids: dict[str, list[int]] = field(default_factory=lambda: {key: [] for key in get_args(RecoveryFilter)})
    errors: Counter[str] = field(default_factory=Counter)

    def summary(self) -> dict:
        return {
            "counts": {key: len(rows) for key, rows in self.ids.items()},
            "current_errors": [
                {"error_code": code, "n": n}
                for code, n in sorted(self.errors.items(), key=lambda pair: (-pair[1], pair[0]))[:12]
            ],
        }


def read_recovery(conn: sqlite3.Connection, where: str, args: list[int]) -> Recovery:
    """只有同项目、双向吻合且 ID 递增的重试才延续同一条链。

    逐条失败留在历史，结果按链末计一次。待核对是原单的独立责任，不能被新单抹掉。
    只读取关联列，按自增 ID 正向传播，避免逐条递归和超长链的平方开销。
    """
    return _classify({row["id"]: row for row in _attempts(conn, where, args)})


def _attempts(conn: sqlite3.Connection, where: str, args: list[int]):
    return conn.execute(
        f"""SELECT id, project_id, status, error_code, retry_of_job_id, superseded_by_job_id
              FROM job WHERE {where} AND (status IN ('failed', 'needs_attention')
                OR retry_of_job_id IS NOT NULL OR superseded_by_job_id IS NOT NULL)
             ORDER BY id""", args)



def project_recovery(project_ids: list[int]) -> dict[int, dict[str, int]]:
    """项目中心只需按项目计组，和生成中心筛选复用同一个判断。"""
    from db import get_conn

    if not project_ids:
        return {}
    buckets: dict[int, dict[int, sqlite3.Row]] = {pid: {} for pid in project_ids}
    marks = ",".join("?" for _ in project_ids)
    with get_conn() as conn:
        for row in _attempts(conn, f"project_id IN ({marks})", project_ids):
            buckets[row["project_id"]][row["id"]] = row
    return {pid: _classify(rows).summary()["counts"] for pid, rows in buckets.items()}


def _classify(records: dict[int, sqlite3.Row]) -> Recovery:
    # 兼容残缺的旧库。回指单向存在或一条旧单有多个后继时，不能替用户认定处理完成。
    broken = {row["retry_of_job_id"] for row in records.values()
              if row["retry_of_job_id"] in records
              and records[row["retry_of_job_id"]]["superseded_by_job_id"] != row["id"]}
    result = Recovery()
    after_failure: set[int] = set()
    for jid, row in records.items():
        status = row["status"]
        if status == "needs_attention":
            result.ids["attention"].append(jid)
            result.errors[row["error_code"] or ""] += 1
        if status != "failed" and jid not in after_failure:
            continue
        successor = row["superseded_by_job_id"]
        if jid in broken:
            result.ids["unverified"].append(jid)
        elif successor is not None:
            child = records.get(successor)
            if (child is None or successor <= jid or child["project_id"] != row["project_id"]
                    or child["retry_of_job_id"] != jid):
                result.ids["unverified"].append(jid)
                continue
            after_failure.add(successor)
            if status == "failed":
                result.ids["history"].append(jid)
        elif status == "failed":
            result.ids["failed"].append(jid)
            result.errors[row["error_code"] or ""] += 1
        elif status in job_state.ACTIVE:
            result.ids["retrying"].append(jid)
        elif status == "succeeded":
            result.ids["recovered"].append(jid)
        elif status == "cancelled":
            result.ids["cancelled"].append(jid)
    return result
