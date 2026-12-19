from __future__ import annotations

import builtins
import json
import sqlite3
from contextlib import nullcontext

from db import get_conn

from .common import ARTIFACT_RECEIPT_SQL, _like_escape, clamp_limit


def _import_refs(sha256: str) -> str:
    return json.dumps(["source_sha256:" + sha256])


def _listing_where(project_ids: list[int] | None, status: str | None,
                   capability: str | None, statuses: list[str] | None,
                   execution_mode: str | None, keyword: str | None,
                   episode_id: int | None, shot_id: int | None,
                   refs_prefix: str | None,
                   hide_superseded: bool = False,
                   recovery_ids: list[int] | None = None,
                   orphan_only: bool = False) -> tuple[str, list[int | str]]:
    conds: list[str] = []
    args: list[int | str] = []
    if project_ids is not None:
        marks = ",".join("?" for _ in project_ids)
        conds.append(f"project_id IN ({marks})")
        args += list(project_ids)
    if orphan_only:
        conds.append("project_id IS NULL")
    wanted = list(statuses or ([] if not status else [status]))
    if wanted:
        marks = ",".join("?" for _ in wanted)
        conds.append(f"status IN ({marks})")
        args += wanted
    if capability:
        conds.append("capability = ?")
        args.append(capability)
    if execution_mode:
        conds.append("execution_mode = ?")
        args.append(execution_mode)
    if episode_id is not None:
        conds.append("episode_id = ?")
        args.append(episode_id)
    if shot_id is not None:
        conds.append("shot_id = ?")
        args.append(shot_id)
    if refs_prefix:
        # 前缀里出现 LIKE 的通配符要转义掉：`%` 混进来会让过滤悄悄变宽，
        # 而那正好是这条存在的理由（宁可少给）的反面
        conds.append("""input_refs_json LIKE ? ESCAPE '\\'""")
        args.append(_like_escape(refs_prefix) + "%")
    if keyword:
        # 只搜 id 与提示词：日志/产物正文不在这张表里，不能假装搜得到。
        # keyword 与 refs_prefix 守同一条纪律：通配符一律转义后再进 LIKE。
        conds.append("""(CAST(id AS TEXT) = ? OR prompt_snapshot LIKE ? ESCAPE '\\')""")
        args += [keyword, f"%{_like_escape(keyword)}%"]
    if recovery_ids is not None:
        # 大项目超过 SQLite 的参数上限时，仍能先筛选再分页。
        conds.append("id IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(recovery_ids))
    elif hide_superseded:
        conds.append("NOT (superseded_by_job_id IS NOT NULL AND status NOT IN ('succeeded', 'needs_attention'))")
    return " AND ".join(conds) or "1", args


class JobsCrudMixin:
    def create(self, data: dict) -> sqlite3.Row:
        with get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO job
                   (project_id, episode_id, shot_id, capability, kind, execution_mode,
                    provider_code, model_code, adapter_version, prompt_snapshot,
                    params_json, input_refs_json, status, priority, idempotency_key,
                    user_confirmed_cloud, quantity, unit, unit_price_micros,
                    cost_micros, currency, pricing_snapshot_json, billable_status,
                    source_version, created_by, rework_of_job_id, engine_instance_id,
                    rework_issue_id, rework_issue_revision, segment_source_json, source_inputs_json, forecast_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'queued',
                           ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (data["project_id"], data.get("episode_id"), data.get("shot_id"),
                 data["capability"], data["kind"], data["execution_mode"],
                 data["provider_code"], data["model_code"],
                 data.get("adapter_version", ""), data.get("prompt_snapshot", ""),
                 json.dumps(data.get("params", {}), ensure_ascii=False, sort_keys=True),
                 json.dumps(data.get("input_refs", []), ensure_ascii=False),
                 int(data.get("priority", 0)), data.get("idempotency_key"),
                 int(bool(data.get("user_confirmed_cloud"))),
                 data.get("quantity"), data.get("unit"),
                 data.get("unit_price_micros"), data.get("cost_micros"),
                 data.get("currency"),
                 json.dumps(data["pricing_snapshot"], ensure_ascii=False, sort_keys=True)
                 if data.get("pricing_snapshot") else None,
                 data.get("billable_status", "not_billable"),
                 data.get("source_version", ""),
                 data.get("created_by"), data.get("rework_of_job_id"),
                 data.get("engine_instance_id"), data.get("rework_issue_id"), data.get("rework_issue_revision"),
                 data.get("segment_source_json"), data.get("source_inputs_json"), data.get("forecast_json")),
            )
            return conn.execute("SELECT * FROM job WHERE id = ?",
                                (cur.lastrowid,)).fetchone()


    def record_import(self, *, project_id: int, episode_id: int | None, shot_id: int | None,
                      capability: str, source_version: str, params: dict, uid: int,
                      key: str | None, filename: str, prompt_snapshot: str,
                      rework_of_job_id: int | None = None, elapsed_ms: int | None = None,
                      source_inputs_json: str | None = None) -> tuple[int, str]:
        """原件已经过业务校验。直接登记产物，没有排队、模型运行或 Worker 状态转移。"""
        with get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO job
                   (project_id, episode_id, shot_id, capability, kind, execution_mode,
                    provider_code, model_code, prompt_snapshot, params_json, input_refs_json,
                    status, finished_at, idempotency_key, source_version, created_by,
                    rework_of_job_id, elapsed_ms, source_inputs_json)
                   VALUES (?,?,?,?,?,'local','local-import',?,?,?,?,
                           'succeeded',datetime('now','localtime'),?,?,?,?,?,?)""",
                (project_id, episode_id, shot_id, capability,
                 "video_local" if capability == "video" else capability,
                 "片段返工" if rework_of_job_id else "本地导入", prompt_snapshot, json.dumps(params, ensure_ascii=False),
                 _import_refs(params["sha256"]), key, source_version, uid, rework_of_job_id, elapsed_ms, source_inputs_json),
            )
            assert cur.lastrowid is not None
            path = f"{cur.lastrowid}/outputs/{filename}"
            conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                         (json.dumps([path]), cur.lastrowid))
            return cur.lastrowid, path

    def record_source_action(self, job_id: int, action: dict) -> None:
        with get_conn() as conn:
            conn.execute("UPDATE job SET source_action_json=? WHERE id=?",
                         (json.dumps(action, ensure_ascii=False), job_id))

    def segment_candidates(self, *, project_id: int, episode_id: int, source_job_id: int,
                           source_version: str) -> builtins.list[sqlite3.Row]:
        """独立生成的短片只在相应原版的片段返工中列出，不作为整镜候选。"""
        with get_conn() as conn:
            return conn.execute(
                f"""SELECT id, status, capability, result_paths_json, segment_source_json,
                           {ARTIFACT_RECEIPT_SQL} FROM job j
                   WHERE segment_source_json IS NOT NULL AND episode_id = ?
                     AND json_extract(segment_source_json, '$.job_id') = ? AND project_id = ?
                     AND shot_id IS NULL AND capability = 'video' AND status = 'succeeded'
                     AND source_version = ? ORDER BY id DESC LIMIT 100""",
                (episode_id, source_job_id, project_id, source_version),
            ).fetchall()

    def batch_video_import(self, *, shot_id: int, uid: int, source_version: str,
                           sha256: str) -> sqlite3.Row | None:
        """仅复用本人对该镜头同一源版本的批量导入，保留单镜主动创建新版本的能力。"""
        with get_conn() as conn:
            return conn.execute(
                """SELECT * FROM job WHERE shot_id = ? AND created_by = ? AND source_version = ?
                     AND input_refs_json = ? AND provider_code = 'local-import'
                     AND idempotency_key GLOB 'shot-batch:*' AND capability = 'video'
                     AND status = 'succeeded' ORDER BY id DESC LIMIT 1""",
                (shot_id, uid, source_version, _import_refs(sha256)),
            ).fetchone()

    def get(self, job_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(
                """SELECT j.*,
                          (SELECT COUNT(*) FROM job r
                            WHERE r.retry_of_job_id = j.id) AS retry_count,
                          (SELECT u.display_name FROM app_user u
                            WHERE u.id = j.reconciled_by) AS reconciled_by_name
                     FROM job j WHERE j.id = ?""", (job_id,)).fetchone()


    def get_many(self, job_ids: list[int] | set[int], *, with_derived: bool = True
                 ) -> dict[int, sqlite3.Row]:
        """一次读回一组作业，键是 id。缺的 id 不出现在结果里。

        列表类接口本来就攒好了一串 id（成片列表要每条的行内 Job、审核队列要
        每条的作业行），逐条 `get()` 就是把一次列表打成 N 次回库。
        `with_derived` 决定要不要带 `retry_count`／`reconciled_by_name` 那两个
        相关子查询——它们是**给队列页显示的**，别的调用方（成片列表）用不上，
        那就别为此多扫两趟。
        """
        ids = sorted({int(i) for i in job_ids if i is not None})
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        derived = """(SELECT COUNT(*) FROM job r WHERE r.retry_of_job_id = j.id)
                        AS retry_count,
                     (SELECT u.display_name FROM app_user u
                       WHERE u.id = j.reconciled_by) AS reconciled_by_name"""
        select = (f"SELECT j.*, {derived} FROM job j" if with_derived
                  else "SELECT j.* FROM job j")
        with get_conn() as conn:
            rows = conn.execute(f"{select} WHERE j.id IN ({marks})", ids).fetchall()
        return {int(row["id"]): row for row in rows}


    def by_key(self, key: str) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute("SELECT * FROM job WHERE idempotency_key = ?",
                                (key,)).fetchone()


    def list(self, project_ids: list[int] | None, status: str | None = None,
             capability: str | None = None, limit: int = 100,
             statuses: list[str] | None = None, execution_mode: str | None = None,
             keyword: str | None = None, episode_id: int | None = None,
             shot_id: int | None = None,
             refs_prefix: str | None = None,
             before_id: int | None = None,
             offset: int = 0,
             hide_superseded: bool = False, *,
             recovery_ids: builtins.list[int] | None = None,
             orphan_only: bool = False,
             conn: sqlite3.Connection | None = None) -> list[sqlite3.Row]:
        """project_ids=None 表示管理员看全部；空列表表示一个都看不见。

        status 与 statuses 是同一件事的两种写法：前者给旧调用方与深链，
        后者给生成中心的多状态筛选（"进行中"＝三个状态一起看）。
        episode_id/shot_id 给创作中心的分镜表用：一集的作业一次取回，
        前端再按 shot_id 分组，避免每行镜头各打一次接口。

        `refs_prefix` 是给"归属写在 input_refs 里"的那类作业用的下推过滤
        （资产生成用 `["op:..."` 开头，见 `asset_studio.build_refs`）。
        为什么值得开这一个参数而不是让调用方自己多取几行再筛：
        同一项目里视频／文档 AI 作业一多，"取最近 N 条再筛"会把要的几条整批挤出窗口，
        界面于是显示"还没有生成记录"——那是**假空态**，不是没数据。
        别的写家不会误命中：docai 存的是对象数组（`[{"doc_id"...`）、
        成片与产线存的是路径数组（`["data/jobs/...`），都不以 `["op:` 开头。

        `before_id` 是队列翻页的游标：只回 id 严格小于它的行（列表本来就是
        `ORDER BY id DESC`）。用游标而不是 offset，是因为 queue 每 3 秒轮询一次、
        期间还在不断入队——offset 翻页会让新入队的行把整页往下挤，人翻第二页时
        会看到第一页末尾那几条重复出现。游标钉在 id 上，新行只会出现在更上面。
        """
        if project_ids is not None and not project_ids:
            return []
        where, args = _listing_where(project_ids, status, capability, statuses,
                                     execution_mode, keyword, episode_id, shot_id, refs_prefix,
                                     hide_superseded, recovery_ids, orphan_only)
        if before_id is not None:
            where += " AND id < ?"
            args.append(before_id)
        args.append(clamp_limit(limit))
        offset_sql = ""
        if offset > 0:
            offset_sql = " OFFSET ?"
            args.append(int(offset))
        with get_conn() if conn is None else nullcontext(conn) as conn:
            # retry_count / reconciled_by_name 是列表要直接显示的派生值。
            # 用相关子查询一次带出，而不是前端拿到 200 行后再逐行问"你被重试过几次"。
            return conn.execute(
                f"""SELECT j.*,
                          (SELECT COUNT(*) FROM job r
                            WHERE r.retry_of_job_id = j.id) AS retry_count,
                          (SELECT u.display_name FROM app_user u
                            WHERE u.id = j.reconciled_by) AS reconciled_by_name
                     FROM job j WHERE {where}
                     ORDER BY j.id DESC LIMIT ?{offset_sql}""", args).fetchall()


    def count_listed(self, project_ids: builtins.list[int] | None, status: str | None = None,
                     capability: str | None = None,
                     statuses: builtins.list[str] | None = None, execution_mode: str | None = None,
                     keyword: str | None = None, episode_id: int | None = None,
                     shot_id: int | None = None,
                     refs_prefix: str | None = None,
                     hide_superseded: bool = False, *,
                     recovery_ids: builtins.list[int] | None = None,
                     orphan_only: bool = False,
                     conn: sqlite3.Connection | None = None) -> int:
        """与列表同口径的总数，覆盖当前筛选的全部页。"""
        if project_ids is not None and not project_ids:
            return 0
        where, args = _listing_where(project_ids, status, capability, statuses,
                                     execution_mode, keyword, episode_id, shot_id, refs_prefix,
                                     hide_superseded, recovery_ids, orphan_only)
        with get_conn() if conn is None else nullcontext(conn) as conn:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM job WHERE {where}", args).fetchone()[0])


    def ids_for_project(self, project_id: int) -> builtins.list[int]:
        with get_conn() as conn:
            return [r["id"] for r in conn.execute(
                "SELECT id FROM job WHERE project_id = ?", (project_id,))]


    def status_of(self, job_id: int) -> str | None:
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM job WHERE id = ?",
                               (job_id,)).fetchone()
        return row["status"] if row else None


    def counts(self) -> dict:
        with get_conn() as conn:
            row = conn.execute(
                """SELECT
                     SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END) AS queued,
                     SUM(CASE WHEN status IN ('starting','running','cancel_requested')
                              THEN 1 ELSE 0 END) AS running
                   FROM job"""
            ).fetchone()
        return {"queued": int(row["queued"] or 0), "running": int(row["running"] or 0)}

    @staticmethod
    def _scope(project_ids: builtins.list[int] | None) -> tuple[str, builtins.list]:
        if project_ids is None:
            return "1", []
        if not project_ids:
            return "0", []
        marks = ",".join("?" for _ in project_ids)
        return f"project_id IN ({marks})", list(project_ids)

    def gc_reference_snapshot(self, project_id: int | None = None) -> dict:
        """收集历史废片 GC 所需的作业清单与全库受保护（已签字/最新成功/在用）作业 ID。"""
        import re

        with get_conn() as conn:
            if project_id is None:
                job_rows = conn.execute(
                    """SELECT id, project_id, shot_id, capability, kind, status,
                              created_at, result_paths_json
                         FROM job
                        ORDER BY id DESC"""
                ).fetchall()
            else:
                job_rows = conn.execute(
                    """SELECT id, project_id, shot_id, capability, kind, status,
                              created_at, result_paths_json
                         FROM job
                        WHERE project_id = ?
                        ORDER BY id DESC""",
                    (project_id,),
                ).fetchall()

            protected: set[int] = set()
            for r in job_rows:
                if r["status"] in ("queued", "starting", "running",
                                   "cancel_requested", "needs_attention"):
                    protected.add(int(r["id"]))

            for sql in (
                "SELECT MAX(id) FROM job WHERE status = 'succeeded' AND shot_id IS NOT NULL "
                "GROUP BY project_id, shot_id, capability",
                "SELECT MAX(id) FROM job WHERE status = 'succeeded' AND shot_id IS NULL "
                "GROUP BY project_id, capability, kind, input_refs_json",
                "SELECT DISTINCT target_id FROM review_item "
                "WHERE target_kind = 'job' AND decision = 'approved'",
                "SELECT DISTINCT job_id FROM audio_clip WHERE job_id IS NOT NULL",
                "SELECT DISTINCT job_id FROM composition WHERE job_id IS NOT NULL",
                # 改判后仍需保留本集采用件、历史成片和排队快照所指的作业，供恢复与复核。
                "SELECT j.id FROM shot s JOIN job j ON j.shot_id=s.id "
                "AND j.id=json_extract(s.adopted_video_json, '$.job_id') WHERE s.adopted_video_json IS NOT NULL",
                """SELECT DISTINCT j.id FROM composition c
                   JOIN json_each(CASE WHEN json_valid(c.timeline_json) THEN c.timeline_json END, '$.shots') part
                   JOIN job j ON j.id=CASE WHEN part.type='object' THEN json_extract(part.value,'$.video.job_id') END
                            AND j.project_id=c.project_id AND j.episode_id=c.episode_id""",
                "SELECT DISTINCT n.job_id FROM pipeline_node_run n "
                "JOIN pipeline_run r ON r.id = n.run_id "
                "WHERE n.job_id IS NOT NULL AND r.cancelled = 0 AND r.finished_at IS NULL",
                "SELECT DISTINCT job_id FROM extraction_run WHERE job_id IS NOT NULL",
            ):
                for row in conn.execute(sql).fetchall():
                    if row[0] is not None:
                        protected.add(int(row[0]))

            job_prefix_re = re.compile(r"(?:^|/|jobs/)(\d+)/")
            ref_texts: builtins.list[str] = []
            for row in conn.execute(
                "SELECT first_frame_image, last_frame_image FROM shot"
            ).fetchall():
                ref_texts.append(str(row[0] or ""))
                ref_texts.append(str(row[1] or ""))
            for row in conn.execute(
                "SELECT ref_images FROM asset UNION ALL SELECT ref_images FROM asset_variant"
            ).fetchall():
                ref_texts.append(str(row[0] or ""))
            for txt in ref_texts:
                for m in job_prefix_re.findall(txt):
                    protected.add(int(m))

        return {"jobs": job_rows, "protected_ids": protected}
