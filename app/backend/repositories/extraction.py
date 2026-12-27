"""抽取运行与候选（W13）。SQL 只出现在这一层。"""
from __future__ import annotations

import json
import sqlite3

from db import get_conn, transaction

_RUN_SELECT = """
    SELECT r.*, j.status AS job_status, j.error_code, j.error_message,
           j.cost_micros, j.currency, j.billable_status, d.rel_path
      FROM extraction_run r
      JOIN job j ON j.id = r.job_id
      LEFT JOIN document d ON d.id = r.doc_id
"""


class ExtractionRepository:
    def create_run(self, *, project_id: int, doc_id: int | None, job_id: int,
                   doc_title: str, base_version: str, content_hash: str,
                   model_code: str, prompt_version: str,
                   created_by: int | None,
                   instruction: str = "", instruction_hash: str = "") -> sqlite3.Row:
        with get_conn() as conn:
            cursor = conn.execute(
                """INSERT INTO extraction_run
                   (project_id, doc_id, job_id, doc_title, base_version, content_hash,
                    model_code, prompt_version, created_by, instruction, instruction_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (project_id, doc_id, job_id, doc_title, base_version, content_hash,
                 model_code, prompt_version, created_by, instruction, instruction_hash),
            )
            return conn.execute(f"{_RUN_SELECT} WHERE r.id = ?",
                                (cursor.lastrowid,)).fetchone()

    def by_job(self, job_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(f"{_RUN_SELECT} WHERE r.job_id = ?", (job_id,)).fetchone()

    def get_run(self, run_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(f"{_RUN_SELECT} WHERE r.id = ?", (run_id,)).fetchone()

    def get_many(self, run_ids: list[int]) -> dict[int, sqlite3.Row]:
        if not run_ids:
            return {}
        marks = ",".join("?" for _ in run_ids)
        with get_conn() as conn:
            rows = conn.execute(f"{_RUN_SELECT} WHERE r.id IN ({marks})", run_ids)
            return {row["id"]: row for row in rows}

    def list_runs(self, project_id: int, limit: int = 30, *, doc_id: int | None = None) -> list[sqlite3.Row]:
        query = f"{_RUN_SELECT} WHERE r.project_id = ?"
        args = [project_id]
        if doc_id is not None:
            query += " AND r.doc_id = ?"
            args.append(doc_id)
        with get_conn() as conn:
            return conn.execute(query + " ORDER BY r.id DESC LIMIT ?", (*args, limit)).fetchall()

    def find_recent(self, doc_id: int, content_hash: str, model_code: str,
                    prompt_version: str, instruction_hash: str = "") -> sqlite3.Row | None:
        """24 小时内同一份正文 + 同一模型 + 同一提示词版本 + 同一额外要求＝同一次抽取（仅复用进行中或已成功）。"""
        with get_conn() as conn:
            return conn.execute(
                f"""{_RUN_SELECT}
                     WHERE r.doc_id = ? AND r.content_hash = ? AND r.model_code = ?
                       AND r.prompt_version = ? AND r.instruction_hash = ?
                       AND r.status IN ('pending', 'done')
                       AND r.created_at > datetime('now','localtime','-1 day')
                     ORDER BY r.id DESC LIMIT 1""",
                (doc_id, content_hash, model_code, prompt_version, instruction_hash)).fetchone()

    def set_status(self, run_id: int, status: str, note: str = "",
                   materialized: bool = False) -> None:
        with get_conn() as conn:
            if materialized:
                conn.execute(
                    """UPDATE extraction_run
                          SET status = ?, note = ?,
                              materialized_at = datetime('now','localtime')
                        WHERE id = ?""", (status, note, run_id))
            else:
                conn.execute("UPDATE extraction_run SET status = ?, note = ? WHERE id = ?",
                             (status, note, run_id))

    def counts(self, run_id: int) -> dict:
        return self.counts_many([run_id])[run_id]

    def finish_pending(self, run_id: int, status: str, note: str,
                       items: list[dict] | None = None) -> None:
        """并行读取可以同时解析同一份产物，但只有第一个请求能提交整批候选。"""
        with transaction() as conn:
            pending = conn.execute(
                "SELECT 1 FROM extraction_run WHERE id = ? AND status = 'pending'",
                (run_id,)).fetchone()
            if not pending:
                return
            if items is not None:
                self.insert_items(run_id, items)
            self.set_status(run_id, status, note, materialized=items is not None)

    def visible_names(self, project_id: int, kind: str) -> list[sqlite3.Row]:
        """批量确认时仅重查当前可见同类型资产的名称，避免反复统计关联镜头。"""
        with get_conn() as conn:
            return conn.execute(
                "SELECT name, aliases FROM asset WHERE kind = ? AND (project_id = ? OR project_id IS NULL)",
                (kind, project_id)).fetchall()

    def counts_many(self, run_ids: list[int]) -> dict[int, dict[str, int]]:
        counts = {rid: {"pending": 0, "accepted": 0, "merged": 0, "rejected": 0}
                  for rid in run_ids}
        if run_ids:
            marks = ",".join("?" for _ in run_ids)
            with get_conn() as conn:
                rows = conn.execute(
                    f"""SELECT run_id, status, COUNT(*) AS n FROM extraction_item
                        WHERE run_id IN ({marks}) GROUP BY run_id, status""", run_ids)
                for row in rows:
                    counts[row["run_id"]][row["status"]] = row["n"]
        return counts

    def items(self, run_id: int, kind: str | None = None,
              status: str | None = None) -> list[sqlite3.Row]:
        clauses = ["i.run_id = ?"]
        args: list = [run_id]
        if kind:
            clauses.append("i.kind = ?")
            args.append(kind)
        if status:
            clauses.append("i.status = ?")
            args.append(status)
        with get_conn() as conn:
            return conn.execute(
                """SELECT i.*, u.display_name AS decided_by_name
                     FROM extraction_item i
                     LEFT JOIN app_user u ON u.id = i.decided_by
                    WHERE """ + " AND ".join(clauses) +
                " ORDER BY CASE i.kind WHEN 'character' THEN 1 WHEN 'scene' THEN 2 "
                "WHEN 'prop' THEN 3 ELSE 4 END, i.id", args).fetchall()

    def get_item(self, item_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(
                """SELECT i.*, u.display_name AS decided_by_name
                     FROM extraction_item i
                     LEFT JOIN app_user u ON u.id = i.decided_by
                    WHERE i.id = ?""", (item_id,)).fetchone()

    def insert_items(self, run_id: int, items: list[dict]) -> int:
        """一次写入；重复物化时先清掉 pending，避免同一批候选出现两遍。"""
        with get_conn() as conn:
            conn.execute(
                "DELETE FROM extraction_item WHERE run_id = ? AND status = 'pending'",
                (run_id,))
            conn.executemany(
                """INSERT INTO extraction_item
                   (run_id, kind, payload, confidence, evidence)
                   VALUES (?, ?, ?, ?, ?)""",
                [(run_id, item["kind"],
                  json.dumps(item["payload"], ensure_ascii=False),
                  item.get("confidence"),
                  json.dumps(item.get("evidence", {}), ensure_ascii=False))
                 for item in items])
            return len(items)

    def decide(self, item_id: int, status: str, user_id: int,
               asset_id: int | None = None) -> bool:
        """把一条候选推到终态。只允许从 pending 出发——两个人同时点，
        第二个返回 False，路由回 409。"""
        with get_conn() as conn:
            changed = conn.execute(
                """UPDATE extraction_item
                      SET status = ?, asset_id = ?, decided_by = ?,
                          decided_at = datetime('now','localtime')
                    WHERE id = ? AND status = 'pending'""",
                (status, asset_id, user_id, item_id)).rowcount
            return changed > 0

    def shots_for_doc(self, doc_id: int) -> list[sqlite3.Row]:
        """某份文档历次抽取里的镜头候选，按运行倒序。导出用。"""
        with get_conn() as conn:
            return conn.execute(
                """SELECT i.* FROM extraction_item i
                     JOIN extraction_run r ON r.id = i.run_id
                    WHERE r.doc_id = ? AND i.kind = 'shot'
                    ORDER BY r.id DESC, i.id""", (doc_id,)).fetchall()


runs = ExtractionRepository()
