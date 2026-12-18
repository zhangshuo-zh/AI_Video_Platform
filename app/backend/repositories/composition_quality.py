"""成片质检当前报告。比较令牌写入，慢请求不能覆盖另一份报告或后来的确认。"""
from __future__ import annotations

import json
from uuid import uuid4

from db import get_conn, transaction


def latest(cid: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM composition_quality WHERE composition_id=?", (cid,)).fetchone()


def _current(conn, row):
    return conn.execute("""SELECT 1 FROM composition WHERE id=? AND project_id=? AND episode_id=?
                        AND version=? AND job_id=? AND output_path=? AND bytes=? AND sha256=?
                        AND timeline_json=? AND params_json=?""", tuple(row[k] for k in (
                            "id", "project_id", "episode_id", "version", "job_id", "output_path",
                            "bytes", "sha256", "timeline_json", "params_json"))).fetchone()


def save(row, user_id: int, snapshot: str, report: dict, previous):
    with transaction() as conn:
        current = latest(row["id"])
        if (tuple(current) if current else None) != (tuple(previous) if previous else None):
            return None
        if not _current(conn, row):
            return None
        conn.execute("""INSERT INTO composition_quality
                        (composition_id, token, snapshot, output_sha256, checked_by, errors, warnings, report_json)
                        VALUES (?,?,?,?,?,?,?,?)
                        ON CONFLICT(composition_id) DO UPDATE SET
                            token=excluded.token, snapshot=excluded.snapshot, output_sha256=excluded.output_sha256,
                            checked_at=excluded.checked_at, checked_by=excluded.checked_by,
                            errors=excluded.errors, warnings=excluded.warnings, report_json=excluded.report_json,
                            confirmed_at=NULL, confirmed_by=NULL, reason=NULL""",
                     (row["id"], uuid4().hex, snapshot, row["sha256"], user_id, report["errors"],
                      report["warnings"], json.dumps(report, ensure_ascii=False, allow_nan=False)))
        return latest(row["id"])


def confirm(row, token: str, user_id: int, reason: str):
    with transaction() as conn:
        if not _current(conn, row):
            return None
        cid = row["id"]
        updated = conn.execute("""UPDATE composition_quality
            SET confirmed_at=datetime('now','localtime'), confirmed_by=?, reason=?
            WHERE composition_id=? AND token=? AND confirmed_at IS NULL AND errors=0 AND warnings>0""",
                               (user_id, reason, cid, token))
        return latest(cid) if updated.rowcount else None


def previous_version(row):
    """仅查本项目、本集的紧邻前版。没有记录时不跨版追溯。"""
    with get_conn() as conn:
        return conn.execute("""SELECT c.*, q.snapshot, q.report_json FROM composition c
            JOIN composition_quality q ON c.id=q.composition_id
            WHERE c.project_id=? AND c.episode_id=? AND c.version=? AND c.sha256=q.output_sha256
              AND q.errors=0 AND json_array_length(q.report_json,'$.visual.feedback')>0""",
                            (row["project_id"], row["episode_id"], row["version"]-1)).fetchone()


def feedback(row, previous, report):
    """反馈不刷新检查人和技术检查时间。只可改未确认且仍是当前版本的报告。"""
    with transaction() as conn:
        if not _current(conn, row):
            return None
        result = conn.execute("""UPDATE composition_quality SET token=?, warnings=?, report_json=?
            WHERE composition_id=? AND token=? AND confirmed_at IS NULL AND snapshot=?""",
                              (uuid4().hex, report["warnings"], json.dumps(report, ensure_ascii=False, allow_nan=False),
                               row["id"], previous["token"], previous["snapshot"]))
        return latest(row["id"]) if result.rowcount else None
