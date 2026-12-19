from __future__ import annotations

import json
import sqlite3
from contextlib import nullcontext
from datetime import datetime

import jobfiles
from config import RESOURCE_CLASSES
from db import get_conn, read_snapshot

from .common import EXPIRED_LEASE_SQL, RESOURCE_CLASS_SQL


def _progress_signal(raw: str | None, now: datetime) -> dict:
    """白名单解析旧的或损坏的资源记录，避免把命令、日志或任意字段带给监控。"""
    try:
        sample = json.loads(raw or "{}")
        phase, value, at = sample["phase"], sample["value"], sample["at"]
        elapsed = (now - datetime.strptime(at, "%Y-%m-%d %H:%M:%S")).total_seconds()
        upper = 9_999_999_999 if phase == "encode" else 100
        if (phase in ("download", "encode", "inference", "task") and elapsed >= 0
                and type(value) in (int, float) and 0 <= value <= upper):
            return {"phase": phase, "value": value, "at": at, "idle_seconds": int(elapsed)}
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    return {}


class JobsHealthMixin:

    def queue_health(self, max_runtime_seconds: int, *, include_resources: bool = False) -> dict:
        """队列健康：把"没人干活"和"刚入队 0.5 秒"分开。

        这些数字只用于提示，**不改任何 Job 状态**——状态真相仍然只在 `status` 一列。
        运行超时只报"超过上限还在跑"，杀进程是 worker 的事（见 `worker.py` 的 deadline）。
        """
        with read_snapshot() as conn:
            # 队列深度与执行中必须按全表算，真实反映 worker 槽位占用；
            # 历史累计（by_status）排除已删除项目的无主作业（project_id IS NULL），
            # 避免已删项目的历史记录长期挂在运行监控面板上干扰判断（账与文件仍在库里，
            # 管理员可在生成中心「无主（项目已删除）」视图查阅）。
            status_counts = conn.execute(
                """SELECT status, COUNT(*) AS total, COUNT(project_id) AS with_project
                     FROM job GROUP BY status"""
            ).fetchall()
            all_status = {r["status"]: int(r["total"]) for r in status_counts}
            by_status = {r["status"]: int(r["with_project"]) for r in status_counts
                         if r["with_project"]}
            oldest = conn.execute(
                """SELECT MIN(queued_at) AS at FROM job WHERE status = 'queued'"""
            ).fetchone()["at"]
            # 把 `log_path` 也取出来：`silent_seconds` 必须按**日志文件的 mtime**
            # 算，不能按 `updated_at`（见下面 running_rows 里的注释）。
            running = conn.execute(
                f"""SELECT id, status, project_id, started_at,
                           CASE WHEN json_valid(resources_json)
                             THEN json_extract(resources_json,'$.progress_signal') END AS sample,
                           capability, provider_code, model_code, execution_mode, log_path, worker_id,
                           {EXPIRED_LEASE_SQL} AS lease_expired
                     FROM job
                    WHERE status IN ('starting','running','cancel_requested')
                    ORDER BY id"""
            ).fetchall()
            # 待核对与未核账单是全库待办。项目删除后仍需核对，不能按历史累计口径过滤。
            # 「待核对作业」只认 status 一列。云端作业建单就是
            # pending_reconciliation、终态也不改它，旧口径把这一档 OR 进来，
            # 结果是每条云端成功作业都让面板 +1，人点进去又被 reconcile 的
            # status 闸挡回 409——数字和能做的事对不上。
            attention = all_status.get("needs_attention", 0)
            # 账单没核清是另一件事，单独给一个读数，界面文案要说明是账单。
            unreconciled = conn.execute(
                """SELECT COUNT(*) AS n FROM job
                    WHERE execution_mode = 'cloud'
                      AND billable_status = 'pending_reconciliation'
                      AND status IN ('succeeded','failed','cancelled')"""
            ).fetchone()["n"]
            resources = self.queue_by_resource(conn=conn) if include_resources else None
        now = datetime.now()

        def age(text: str | None) -> int | None:
            if not text:
                return None
            try:
                return max(0, int((now - datetime.strptime(text, "%Y-%m-%d %H:%M:%S"))
                                  .total_seconds()))
            except ValueError:
                return None

        running_rows = []
        for r in running:
            started = age(r["started_at"])
            log = jobfiles.stat_log(r["log_path"]) if r["log_path"] else None
            running_rows.append({
                # project_id 是给 worker_status 做可见性过滤用的；log_path 不再往外给：
                # 前端零引用，而它会把服务器目录结构摆进任何登录者的响应里
                "id": r["id"], "status": r["status"], "project_id": r["project_id"],
                "capability": r["capability"], "provider": r["provider_code"],
                "model": r["model_code"], "execution_mode": r["execution_mode"],
                "started_seconds": started, "worker_id": r["worker_id"],
                "last_log_at": log["mtime"] if log else None,
                # 续租会改 updated_at。没有可读日志时，按任务开始时间计算观察窗口。
                "silent_seconds": log["silent_seconds"] if log and log["exists"] else started,
                "progress_signal": _progress_signal(r["sample"], now),
                "lease_expired": bool(r["lease_expired"]),
                "over_runtime": started is not None and started > max_runtime_seconds,
            })
        health = {
            "by_status": by_status,
            "queued": all_status.get("queued", 0),
            "running": sum(all_status.get(s, 0) for s in
                           ("starting", "running", "cancel_requested")),
            "oldest_queued_seconds": age(oldest),
            "running_jobs": running_rows,
            "expired_leases": sum(row["lease_expired"] for row in running_rows),
            "needs_attention": attention,
            "unreconciled_cloud": int(unreconciled or 0),
        }
        if resources is not None:
            health["by_resource"] = resources
        return health


    def queue_by_resource(self, *, conn: sqlite3.Connection | None = None) -> dict:
        """按全库在途作业分桶，含无主作业。"""
        with (get_conn() if conn is None else nullcontext(conn)) as db:
            rows = db.execute(
                f"""SELECT {RESOURCE_CLASS_SQL} AS cls, status, COUNT(*) AS n
                      FROM job
                     WHERE status IN ('queued','starting','running','cancel_requested')
                     GROUP BY cls, status"""
            ).fetchall()
        out = {name: {"queued": 0, "running": 0} for name in RESOURCE_CLASSES}
        for row in rows:
            bucket = out.setdefault(row["cls"], {"queued": 0, "running": 0})
            key = "queued" if row["status"] == "queued" else "running"
            bucket[key] += int(row["n"])
        return out
