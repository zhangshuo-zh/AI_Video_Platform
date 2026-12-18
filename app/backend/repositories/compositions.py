"""成片记录查询。手动合成选片由 jobs.working_videos 统一处理。

SQL 只在这一层。成片状态**不存库**：由关联 Job 现算（见 composition/service.py），
所以这里没有 status 列，也没有"同步状态"的方法。
"""
from __future__ import annotations

import json
import sqlite3

from db import get_conn


# 版本列表只附上次检查的计数，打开报告后再验证实物。
_WITH_EPISODE = """SELECT c.*, e.seq AS episode_seq, e.title AS episode_title,
                   q.checked_at AS quality_checked, q.confirmed_at AS quality_confirmed,
                   q.errors AS quality_errors, q.warnings AS quality_warnings
                 FROM composition c JOIN episode e ON e.id=c.episode_id
                 LEFT JOIN composition_quality q ON q.composition_id=c.id AND q.output_sha256=c.sha256 """


# 旧版可能只在时间线记录用途。所有读侧查询统一使用别名 c。
COMPOSITION_MODE_SQL = """COALESCE(
    CASE WHEN json_valid(c.params_json) THEN NULLIF(json_extract(c.params_json, '$.mode'), '') END,
    CASE WHEN json_valid(c.timeline_json) THEN NULLIF(json_extract(c.timeline_json, '$.mode'), '') END,
    'standard')"""


class CompositionRepository:
    def bind_job(self, job_id: int, params: dict) -> None:
        with get_conn() as conn:
            conn.execute("UPDATE job SET params_json = ? WHERE id = ?",
                         (json.dumps(params, ensure_ascii=False, sort_keys=True), job_id))

    def create(self, *, project_id: int, episode_id: int,
               pipeline_run_id: int | None, version: int,
               timeline: dict, params: dict, job_id: int | None,
               created_by: int | None) -> sqlite3.Row:
        with get_conn() as conn:
            cursor = conn.execute(
                """INSERT INTO composition
                   (project_id, episode_id, pipeline_run_id, version,
                    timeline_json, params_json, job_id, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (project_id, episode_id, pipeline_run_id, version,
                 json.dumps(timeline, ensure_ascii=False, sort_keys=True),
                 json.dumps(params, ensure_ascii=False, sort_keys=True),
                 job_id, created_by))
            return conn.execute(
                "SELECT * FROM composition WHERE id = ?",
                (cursor.lastrowid,)).fetchone()

    def get(self, composition_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(
                _WITH_EPISODE + "WHERE c.id = ?", (composition_id,)).fetchone()

    def by_job(self, job_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(
                "SELECT * FROM composition WHERE job_id = ?",
                (job_id,)).fetchone()

    def list_for_project(self, project_id: int,
                         episode_id: int | None = None) -> list[sqlite3.Row]:
        sql = _WITH_EPISODE + "WHERE c.project_id = ?"
        args: list = [project_id]
        if episode_id is not None:
            sql += " AND c.episode_id = ?"
            args.append(episode_id)
        sql += " ORDER BY c.id DESC"
        with get_conn() as conn:
            return conn.execute(sql, args).fetchall()

    def previous_render(self, project_id: int, episode_id: int, version: int, preferred: int | None):
        """返工和副本只认各自指定的原版，其余取最近成功的同集正式成片。"""
        with get_conn() as conn:
            return conn.execute(f"""
                SELECT c.*, j.resources_json, j.result_paths_json FROM composition c
                JOIN job j ON j.id=c.job_id
                WHERE c.project_id=? AND c.episode_id=? AND c.version<?
                  AND (? IS NULL OR c.id=?) AND {COMPOSITION_MODE_SQL}='standard'
                  AND j.project_id=c.project_id AND j.episode_id=c.episode_id
                  AND j.status='succeeded' AND j.provider_code='ffmpeg' AND j.model_code='ffmpeg-compose-1'
                  AND j.shot_id IS NULL AND c.sha256 IS NOT NULL AND c.output_path IS NOT NULL
                ORDER BY c.version DESC LIMIT 1""",
                (project_id, episode_id, version, preferred, preferred)).fetchone()

    def next_version(self, episode_id: int) -> int:
        """同一集的下一个成片版本。并发插入由 UNIQUE(episode_id,version) 兜底。"""
        with get_conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS v "
                "FROM composition WHERE episode_id = ?",
                (episode_id,)).fetchone()
            return int(row["v"])

    def review_versions(self, project_id: int, episode_id: int, source_ids: set[int]) -> list[sqlite3.Row]:
        """仅回读带问题的成片与各模式最新成功成片，避免传回整集所有历史时间线。"""
        if not source_ids:
            return []
        slots = ",".join("?" for _ in source_ids)
        with get_conn() as conn:
            return conn.execute(f"""
                WITH versions AS (
                    SELECT c.id, c.job_id, c.version, {COMPOSITION_MODE_SQL} AS mode, j.status
                    FROM composition c JOIN job j ON j.id=c.job_id
                    WHERE c.project_id=? AND c.episode_id=? AND j.project_id=c.project_id
                      AND j.episode_id=c.episode_id AND j.shot_id IS NULL
                      AND j.provider_code='ffmpeg' AND j.capability='video'
                )
                SELECT v.*, c.timeline_json, c.output_path, c.duration_ms, c.sha256
                  FROM versions v JOIN composition c ON c.id=v.id
                 WHERE v.job_id IN ({slots}) OR v.id IN (
                     SELECT MAX(id) FROM versions WHERE status='succeeded' GROUP BY mode)
                ORDER BY v.version DESC""", (project_id, episode_id, *source_ids)).fetchall()

    def attach_job(self, composition_id: int, job_id: int) -> None:
        with get_conn() as conn:
            conn.execute(
                """UPDATE composition SET job_id = ?,
                          updated_at = datetime('now','localtime')
                    WHERE id = ? AND job_id IS NULL""",
                (job_id, composition_id))

    def record_output(self, composition_id: int, *, output_path: str,
                      sha256: str, bytes_: int, duration_ms: int | None,
                      width: int | None, height: int | None) -> None:
        with get_conn() as conn:
            conn.execute(
                """UPDATE composition
                      SET output_path = ?, sha256 = ?, bytes = ?,
                          duration_ms = ?, width = ?, height = ?,
                          updated_at = datetime('now','localtime')
                    WHERE id = ?""",
                (output_path, sha256, bytes_, duration_ms, width, height,
                 composition_id))

    def count_for_project(self, project_id: int) -> int:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM composition WHERE project_id = ?",
                (project_id,)).fetchone()
            return int(row["c"] or 0)


compositions = CompositionRepository()
