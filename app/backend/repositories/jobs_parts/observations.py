"""队列与执行资源的只读统计。"""
import json

from db import get_conn
from .common import RESOURCE_CLASS_SQL


def active_count() -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM job WHERE status IN ('queued', 'starting', 'running', 'cancel_requested')"
        ).fetchone()
        return int(row[0])


def concurrency_samples(limit: int) -> list[dict]:
    with get_conn() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT capability, provider_code, resources_json FROM job
                WHERE status = 'succeeded'
                  AND resources_json IS NOT NULL
                  AND resources_json NOT IN ('{}', '')
                ORDER BY id DESC LIMIT ?""",
            (limit,)).fetchall()]


def running_resources() -> dict[str, int]:
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT {RESOURCE_CLASS_SQL} AS cls, COUNT(*) AS n FROM job
                WHERE status IN ('starting','running','cancel_requested') GROUP BY cls"""
        ).fetchall()
        return {str(row["cls"]): int(row["n"]) for row in rows}


def enabled_instances():
    with get_conn() as conn:
        return conn.execute(
            "SELECT id, engine_code FROM engine_instance WHERE enabled = 1 ORDER BY id DESC"
        ).fetchall()


def has_worker_heartbeat(pid: int, since: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT 1 FROM worker_node
                WHERE pid = ? AND heartbeat_at >= ? LIMIT 1""",
            (pid, since)
        ).fetchone()
    return row is not None


def queued_by_project() -> dict[int, int]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT project_id, COUNT(*) AS n
                 FROM job
                WHERE status = 'queued' AND project_id IS NOT NULL
                GROUP BY project_id""").fetchall()
    return {int(r["project_id"]): int(r["n"]) for r in rows}


def engine_queue_impacts(visible: set[int] | None, window_seconds: int) -> list[dict]:
    """最近两次探测都明确失败时，按可见项目和明确绑定的实例聚合。读路径不探活。"""
    if (visible is not None and not visible) or window_seconds <= 0:
        return []
    params = {"projects": None if visible is None else json.dumps(sorted(visible)),
              "since": f"-{window_seconds} seconds"}
    # 先选最近两条，再检查结论。若先过滤 missing，会跳过中间的成功、未知或端点变更。
    with get_conn() as conn:
        rows = conn.execute("""
            WITH waiting AS (
                SELECT project_id, engine_instance_id, MIN(id) AS job_id, COUNT(*) AS affected_count
                  FROM job
                 WHERE status='queued' AND execution_mode='local'
                   AND project_id IS NOT NULL AND engine_instance_id IS NOT NULL
                   AND (:projects IS NULL OR project_id IN (SELECT value FROM json_each(:projects)))
                 GROUP BY project_id, engine_instance_id
            )
            SELECT w.* FROM waiting w
              JOIN engine_instance i ON i.id=w.engine_instance_id AND i.enabled=1
              JOIN engine_probe_log a ON a.id=(SELECT id FROM engine_probe_log
                  WHERE instance_id=i.id ORDER BY id DESC LIMIT 1)
              JOIN engine_probe_log b ON b.id=(SELECT id FROM engine_probe_log
                  WHERE instance_id=i.id ORDER BY id DESC LIMIT 1 OFFSET 1)
             WHERE a.state='missing' AND b.state='missing'
               AND a.engine_code=i.engine_code AND b.engine_code=i.engine_code
               AND a.endpoint=i.endpoint AND b.endpoint=i.endpoint
               AND b.created_at>=i.updated_at
               AND b.created_at>=datetime('now','localtime',:since)
               AND a.created_at BETWEEN b.created_at AND datetime('now','localtime')
             ORDER BY w.project_id, w.engine_instance_id""", params)
        return [dict(row) for row in rows]
