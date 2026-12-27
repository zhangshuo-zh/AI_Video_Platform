"""项目生产工作台的聚合读（0037 之后新增，只读不写）。

为什么要单独一个仓储而不是把 SQL 写进 `production.py`：这一层的价值就是
"一条集一次查完"。工作台每次打开一集都要算九个阶段，如果按阶段各打各的查询，
一集 13 镜会变成几十趟库——和 v0.102 那轮把资产列表从相关子查询改派生表
是同一件事，别再犯第二次。

三条口径纪律：

1. **只数已有的事实**，不预测。`pending`／`failed`／`blocked` 全部来自
   `job.status`、`review_item.decision`、`asset.ref_images` 这些库里真有的列；
   "预计等待时间"这种算不出来的东西一律不给字段（任务书 §7.1 资源检查也写了
   "仅在能够可靠计算时展示"）。
2. **不复用别模块的算法**，只调用它们的出口：源版本判定走
   `services.shots_view()`，签字走 `repositories.reviews`，取片规则走
   `composition.timeline`。这里出现的 SQL 只负责"把行捞齐并数一遍"。
3. **集与项目不混**：资产是项目级的（可跨集复用），所以缺参考图这类计数
   按项目算，镜头／作业／成片按集算。工作台必须说清这个数字是谁的。
"""
from __future__ import annotations

import sqlite3

from db import get_conn
from .compositions import COMPOSITION_MODE_SQL
from .jobs_parts.common import ARTIFACT_RECEIPT_SQL


class ProductionRepository:
    # ---------- 引用关系（影响分析用） ----------

    def referencing_shot_rows(self, asset_id: int) -> list[sqlite3.Row]:
        """把这条资产指到分镜上的镜头，**直接引用与形态引用一次查齐**。

        为什么要 UNION 成一条：`assets.referencing_shots()` 与
        `variants.referencing_shots()` 各回一边，而后者只带 shot_id 回来——
        影响分析要的是"哪一集第几镜"，分两次查再拼就是把 N+1 换个地方写。
        两条都走 `json_each` 而不是 LIKE：LIKE 会把 12 匹配进 112／120，
        引用关系错了比没有更糟。
        """
        sql = """
            SELECT DISTINCT s.id AS shot_id, s.seq AS seq, s.episode_id AS episode_id,
                   e.project_id AS project_id
              FROM shot s
              JOIN episode e ON e.id = s.episode_id
             WHERE (json_valid(s.asset_ids)
                    AND EXISTS (SELECT 1 FROM json_each(s.asset_ids) j
                                 WHERE CAST(j.value AS INTEGER) = ?))
                OR (json_valid(s.variant_ids)
                    AND EXISTS (SELECT 1 FROM json_each(s.variant_ids) v
                                  JOIN asset_variant av ON av.id = CAST(v.value AS INTEGER)
                                 WHERE av.asset_id = ?))
             ORDER BY e.project_id, s.episode_id, s.seq"""
        with get_conn() as conn:
            return conn.execute(sql, (asset_id, asset_id)).fetchall()

    def recent_character_appearances(self, project_id: int, asset_id: int) -> list[sqlite3.Row]:
        """按时间取曾通过的视频，服务层复核当前清单后再按镜头去重和截断。"""
        with get_conn() as conn:
            return conn.execute(
                f"""SELECT s.id AS shot_id, s.seq, s.summary, s.variant_ids, e.id AS episode_id,
                              e.seq AS episode_seq, j.id AS job_id, j.finished_at, j.result_paths_json,
                              j.status, j.capability, {ARTIFACT_RECEIPT_SQL}
                         FROM episode e JOIN shot s ON s.episode_id = e.id
                         JOIN job j ON j.shot_id = s.id AND j.project_id = e.project_id
                        WHERE e.project_id = ? AND j.capability = 'video' AND j.status = 'succeeded'
                          AND (
                              EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(s.asset_ids)
                                  THEN s.asset_ids ELSE '[]' END) x WHERE CAST(x.value AS INTEGER) = ?)
                              OR EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(s.variant_ids)
                                  THEN s.variant_ids ELSE '[]' END) x
                                  JOIN asset_variant av ON av.id = CAST(x.value AS INTEGER) WHERE av.asset_id = ?)
                          )
                          AND EXISTS (SELECT 1 FROM review_item r
                               WHERE r.project_id = e.project_id AND r.target_kind = 'job' AND r.target_id = j.id
                                 AND r.decision = 'approved')
                        ORDER BY j.finished_at DESC, j.id DESC""",
                (project_id, asset_id, asset_id),
            ).fetchall()

    # ---------- 集内文档与解析 ----------

    def documents_by_episode(self, ids: list[int]) -> dict[int, dict[str, int]]:
        result: dict[int, dict[str, int]] = {eid: {} for eid in ids}
        if ids:
            with get_conn() as conn:
                for r in conn.execute(f"""SELECT episode_id, kind, COUNT(*) AS n FROM document
                       WHERE episode_id IN ({','.join('?' for _ in ids)}) GROUP BY episode_id, kind""", ids):
                    result[r["episode_id"]][r["kind"]] = r["n"]
        return result

    def documents_by_kind(self, episode_id: int) -> dict[str, int]:
        return self.documents_by_episode([episode_id])[episode_id]

    def pending_extraction_items(self, episode_id: int) -> dict:
        """这一集的文档里，还没被人处置过的候选有多少。

        走 `extraction_run.doc_id → document.episode_id`：候选本身不挂集，
        它挂的是"哪一次抽取"，而抽取挂的是文档。中间那一跳不能省，
        否则会把同一项目别的集的候选也算进来。
        """
        with get_conn() as conn:
            row = conn.execute(
                """SELECT COUNT(*) AS pending,
                          SUM(CASE WHEN i.kind = 'character' THEN 1 ELSE 0 END) AS characters,
                          SUM(CASE WHEN i.kind = 'scene' THEN 1 ELSE 0 END) AS scenes,
                          SUM(CASE WHEN i.kind = 'prop' THEN 1 ELSE 0 END) AS props
                     FROM extraction_item i
                     JOIN extraction_run r ON r.id = i.run_id
                     JOIN document d ON d.id = r.doc_id
                    WHERE d.episode_id = ? AND i.status = 'pending'""",
                (episode_id,)).fetchone()
        return {"pending": int(row["pending"] or 0),
                "characters": int(row["characters"] or 0),
                "scenes": int(row["scenes"] or 0),
                "props": int(row["props"] or 0)}

    def extractions_by_episode(self, ids: list[int]) -> dict[int, dict]:
        """候选总数与最新解析任务各按集分组，避免一条任务因多条候选被重复统计。"""
        out: dict[int, dict] = {eid: dict(runs=0, items=0, pending=0, active=0,
                                       latest_run_status="", latest_job_status="") for eid in ids}
        if not ids:
            return out
        marks = ",".join("?" for _ in ids)
        with get_conn() as conn:
            for row in conn.execute(
                f"""SELECT d.episode_id, COUNT(DISTINCT r.id) AS runs, COUNT(i.id) AS items,
                           SUM(CASE WHEN i.status='pending' THEN 1 ELSE 0 END) AS pending
                      FROM extraction_run r JOIN document d ON d.id=r.doc_id
                      LEFT JOIN extraction_item i ON i.run_id=r.id
                     WHERE d.episode_id IN ({marks}) GROUP BY d.episode_id""", ids):
                out[row["episode_id"]].update(runs=row["runs"], items=row["items"], pending=row["pending"])
            for row in conn.execute(
                f"""SELECT * FROM (
                       SELECT d.episode_id, r.status AS run_status, j.status AS job_status,
                              ROW_NUMBER() OVER (PARTITION BY d.episode_id ORDER BY r.id DESC) AS pos,
                              SUM(CASE WHEN j.status IN ('queued','starting','running','cancel_requested')
                                   THEN 1 ELSE 0 END) OVER (PARTITION BY d.episode_id) AS active_jobs
                         FROM extraction_run r JOIN document d ON d.id=r.doc_id
                         JOIN job j ON j.id=r.job_id WHERE d.episode_id IN ({marks})
                    ) WHERE pos=1""", ids):
                out[row["episode_id"]].update(active=row["active_jobs"], latest_run_status=row["run_status"],
                                               latest_job_status=row["job_status"])
        return out

    def extraction_runs(self, episode_id: int) -> dict:
        return self.extractions_by_episode([episode_id])[episode_id]

    # ---------- 项目级资产 ----------

    def asset_gaps(self, project_id: int) -> dict:
        """资产准备的缺口：总数、没有参考图的、没有一致性提示词的、没有任何形态的人物。

        `ref_images` 存的是 JSON 文本，空清单是 `'[]'` 而不是空串——
        直接 `= ''` 判会永远判不出"没有参考图"（v0.96 就在生产前检查上撞过一次）。
        """
        with get_conn() as conn:
            row = conn.execute(
                """SELECT COUNT(*) AS total,
                          SUM(CASE WHEN ref_images IN ('', '[]', 'null') THEN 1 ELSE 0 END)
                              AS no_ref_image,
                          SUM(CASE WHEN TRIM(COALESCE(consistency_prompt, '')) = ''
                              THEN 1 ELSE 0 END) AS no_consistency
                     FROM asset WHERE project_id = ?""", (project_id,)).fetchone()
            with get_conn() as conn:
                characters = conn.execute(
                    """SELECT COUNT(*) AS n FROM asset a
                        WHERE a.project_id = ? AND a.kind = 'character'
                          AND NOT EXISTS (SELECT 1 FROM asset_variant v WHERE v.asset_id = a.id)""",
                    (project_id,)).fetchone()
        return {"total": int(row["total"] or 0),
                "no_ref_image": int(row["no_ref_image"] or 0),
                "no_consistency": int(row["no_consistency"] or 0),
                "character_without_variant": int(characters["n"] or 0)}

    # ---------- 镜头作业 ----------

    def attention_by_episode(self, project_id: int, ids: list[int]) -> dict[int, dict[int, str]]:
        """历史尝试可能仍在等待账单，按所属集分别列出。"""
        out: dict[int, dict[int, str]] = {eid: {} for eid in ids}
        if ids:
            with get_conn() as conn:
                rows = conn.execute(
                    f"""SELECT id, episode_id, status FROM job
                        WHERE project_id=? AND episode_id IN ({','.join('?' for _ in ids)})
                          AND (status='needs_attention'
                               OR (execution_mode='cloud' AND billable_status='pending_reconciliation'
                                   AND status IN ('succeeded','failed','cancelled')))
                        ORDER BY id""", (project_id, *ids))
                for row in rows:
                    out[row["episode_id"]][row["id"]] = "result" if row["status"] == "needs_attention" else "billing"
        return out

    def attention_jobs(self, project_id: int, episode_id: int) -> dict[int, str]:
        return self.attention_by_episode(project_id, [episode_id])[episode_id]

    def audio_by_episode(self, ids: list[int]) -> dict[int, dict]:
        out: dict[int, dict] = {eid: {} for eid in ids}
        if ids:
            with get_conn() as conn:
                for row in conn.execute(
                    f"""SELECT episode_id, kind, status, COUNT(*) AS n FROM audio_clip
                        WHERE episode_id IN ({','.join('?' for _ in ids)})
                        GROUP BY episode_id, kind, status""", ids):
                    out[row["episode_id"]].setdefault(row["kind"], {})[row["status"]] = row["n"]
        return out

    def audio_status(self, episode_id: int) -> dict[str, dict[str, int]]:
        return self.audio_by_episode([episode_id])[episode_id]

    # ---------- 成片 ----------

    def signed_candidates(self, project_id: int, episode_id: int) -> list[sqlite3.Row]:
        """可能已交付的版本倒序。由交付服务核对签字与实际文件后再读一份时间线。"""
        with get_conn() as conn:
            return conn.execute(f"""
                SELECT c.id AS composition_id, c.version, c.sha256, c.output_path,
                       j.id, j.status, j.capability, j.result_paths_json, {ARTIFACT_RECEIPT_SQL}
                  FROM composition c JOIN project p ON p.id=c.project_id
                  JOIN job j ON j.id=c.job_id AND j.episode_id=c.episode_id AND j.project_id=c.project_id
                 WHERE c.project_id=? AND c.episode_id=? AND j.status='succeeded'
                   AND {COMPOSITION_MODE_SQL}=p.delivery_mode
                   AND EXISTS (SELECT 1 FROM review_item r WHERE r.target_kind='job'
                               AND r.target_id=j.id AND r.anchor='artifact' AND r.decision='approved')
                 ORDER BY c.version DESC""", (project_id, episode_id)).fetchall()

    def delivery_candidates(self, project_id: int, episode_id: int | None = None, *,
                            with_evidence: bool = True) -> list[sqlite3.Row]:
        """每集按用途只取最新版本。没有合成记录的集也返回项目目标。"""
        scope = "AND e.id = ?" if episode_id is not None else ""
        args = (project_id, episode_id) if episode_id is not None else (project_id,)
        # 跨项目卡只数签字。工作台在排序后才取目标版报告的必要字段，不读归档文件。
        fields = joins = ""
        if with_evidence:
            fields = """, q.snapshot AS quality_snapshot, q.output_sha256 AS quality_source,
                     q.confirmed_at, q.errors AS quality_errors, q.warnings AS quality_warnings,
                     json_extract(q.report_json, '$.truncated') AS truncated,
                     json_extract(q.report_json, '$.metrics.decoded') AS decoded,
                     source.bytes, source.timeline_json, source.params_json AS source_params,
                     (SELECT MAX(d.revision) FROM delivery_package d
                       WHERE r.mode = r.delivery_mode AND d.composition_id = r.composition_id
                         AND d.project_id = r.project_id AND d.episode_id = r.episode_id
                         AND json_extract(d.manifest_json, '$.project_id') = r.project_id
                         AND json_extract(d.manifest_json, '$.episode_id') = r.episode_id
                         AND json_extract(d.manifest_json, '$.composition_id') = r.composition_id
                         AND json_extract(d.manifest_json, '$.revision') = d.revision
                         AND json_extract(d.manifest_json, '$.version') = r.version
                         AND json_extract(d.manifest_json, '$.source_sha256') = r.sha256
                         AND json_extract(d.manifest_json, '$.mode') = r.mode) AS package_revision"""
            joins = """LEFT JOIN composition_quality q ON q.composition_id = r.composition_id
                         AND r.mode = r.delivery_mode
                       LEFT JOIN composition source ON source.id = q.composition_id"""
        with get_conn() as conn:
            return conn.execute(
                f"""WITH candidates AS (
                        SELECT e.id AS episode_id, p.id AS project_id, p.delivery_mode,
                               c.id AS composition_id, c.version, c.job_id, c.output_path, c.sha256,
                               {COMPOSITION_MODE_SQL} AS mode,
                               COUNT(c.id) OVER (PARTITION BY e.id) AS versions
                          FROM episode e JOIN project p ON p.id = e.project_id
                          LEFT JOIN composition c ON c.episode_id = e.id AND c.project_id = p.id
                         WHERE p.id = ? {scope}
                     ), ranked AS (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY episode_id, mode ORDER BY version DESC) AS rn
                          FROM candidates
                     )
                     SELECT r.*, j.id, j.status, j.capability, j.result_paths_json, {ARTIFACT_RECEIPT_SQL}
                            {fields}
                       FROM ranked r LEFT JOIN job j ON j.id = r.job_id
                        AND j.project_id = r.project_id AND j.episode_id = r.episode_id
                      {joins}
                      WHERE r.rn = 1""", args).fetchall()

    def episode_progress(self, project_id: int) -> dict[int, dict]:
        """项目概览显示有过成功视频的镜头数，新失败保留历史产出。"""
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT s.episode_id, COUNT(*) AS shots,
                          SUM(EXISTS(SELECT 1 FROM job j WHERE j.shot_id = s.id
                              AND j.project_id = e.project_id AND j.episode_id = e.id
                              AND j.capability = 'video' AND j.status = 'succeeded')) AS succeeded
                     FROM shot s JOIN episode e ON e.id = s.episode_id
                    WHERE e.project_id = ? GROUP BY s.episode_id""", (project_id,)).fetchall()
        return {r["episode_id"]: {"shots": r["shots"], "videos_succeeded": r["succeeded"]}
                for r in rows}

    def composition_count(self, project_id: int) -> int:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM composition WHERE project_id = ?",
                (project_id,)).fetchone()
        return int(row["n"] or 0)


production = ProductionRepository()
