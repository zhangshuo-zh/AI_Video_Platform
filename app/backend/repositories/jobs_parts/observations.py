"""队列与执行资源的只读统计。"""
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
