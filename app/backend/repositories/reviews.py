"""校验报告与人工签字（W14；0025 起审核对象多态化）。SQL 只在这一层。

审核对象只有两档：
  * `document`——审的是正文的某一版，`base_version` 是正文 sha256，锚点是字符偏移；
  * `job`——审的是某条已成功作业的产物，`base_version` 是产物清单摘要，
    锚点是 `artifact`（整条作业）或 `artifact:<下标>`（某一件产物）。

两档共用一张表、一套签字语义（改判不叠历史、版本失配就作废）。产线的
「关键帧验收」「镜头审核」都落在 `job` 这一档：**审核结论只有这一个写入口**，
产线只存引用，不复制结论。
"""
from __future__ import annotations

import json
import sqlite3

from db import get_conn
from .jobs_parts.common import ARTIFACT_RECEIPT_SQL

DOCUMENT = "document"
JOB = "job"
# 0041 第三档：审的是"允许不允许发生一次动作"（智能体要执行的某一步），
# 绑的是那一步的参数指纹，不是内容指纹。写入口仍然是审核中心这一个——
# 为智能体另建一张"待审批"表会造出第二个签字处，与不变量 3 直接撞。
AGENT_ACTION = "agent_action"
# 一次动作只有一个可签点：整步批准或驳回。不像产物那样逐件签，
# 因为"执行这组参数"是不可拆的一件事——拆开就出现"批了一半的步骤"。
AGENT_ACTION_ANCHOR = "execute"

# 「可以被人审的作业」的列清单与判据：单项目版与多项目版共用一份，
# 只差作用域（`j.project_id = ?` / `IN (...)`）和窗口层。各写一份的话，
# 改一次判据（例如以后要排除某种 provider）就得记得改两处。
_JOB_QUEUE_COLUMNS = f"""j.id AS job_id, j.project_id, j.capability, j.kind,
          j.execution_mode, {ARTIFACT_RECEIPT_SQL}, j.model_code,
          j.shot_id, j.episode_id, j.status, j.rework_of_job_id,
          j.result_paths_json, j.finished_at,
          s.seq AS shot_seq, e.seq AS episode_seq, e.title AS episode_title"""
_JOB_QUEUE_FROM = """FROM job j
          LEFT JOIN shot s ON s.id = j.shot_id
          LEFT JOIN episode e ON e.id = j.episode_id"""
_JOB_QUEUE_WHERE = """j.status = 'succeeded'
          AND j.capability IN ('image','video')
          AND j.result_paths_json NOT IN ('', '[]')"""


class ReviewRepository:
    # 审核对象的三档。挂在类上是为了调用方写 `reviews.DOCUMENT`——
    # `from … import reviews` 是单例导入，模块级常量那样写取不到。
    DOCUMENT = DOCUMENT
    JOB = JOB
    AGENT_ACTION = AGENT_ACTION
    AGENT_ACTION_ANCHOR = AGENT_ACTION_ANCHOR

    # ---------- gate：仍然只针对文档（规则校验器读的是正文） ----------
    def create_gate(self, *, project_id: int, doc_id: int, base_version: str,
                    status: str, findings: list[dict], summary: dict,
                    created_by: int | None) -> sqlite3.Row:
        with get_conn() as conn:
            cursor = conn.execute(
                """INSERT INTO review_gate
                   (project_id, doc_id, base_version, status, findings_json,
                    summary_json, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_id, doc_id, base_version, status,
                 json.dumps(findings, ensure_ascii=False),
                 json.dumps(summary, ensure_ascii=False), created_by))
            return conn.execute("SELECT * FROM review_gate WHERE id = ?",
                                (cursor.lastrowid,)).fetchone()

    def latest_gate(self, doc_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute(
                "SELECT * FROM review_gate WHERE doc_id = ? ORDER BY id DESC LIMIT 1",
                (doc_id,)).fetchone()

    def document_queue_summaries(self, versions: dict[int, str], whole_anchor: str) -> dict[int, sqlite3.Row]:
        """一次读取队列所需的最新报告摘要，以及当前磁盘版本的签字计数。"""
        if not versions:
            return {}
        with get_conn() as conn:
            rows = conn.execute(
                """WITH requested(doc_id, version) AS (
                       SELECT CAST(key AS INTEGER), value FROM json_each(?)
                   )
                   SELECT d.doc_id, g.base_version, g.status, g.created_at, g.summary_json,
                          COUNT(CASE WHEN r.anchor = ? THEN 1 END) AS whole_signed,
                          COUNT(CASE WHEN r.decision = 'approved' THEN 1 END) AS approved,
                          COUNT(CASE WHEN r.decision = 'rejected' THEN 1 END) AS rejected,
                          COUNT(CASE WHEN r.decision = 'returned' THEN 1 END) AS returned
                     FROM requested d
                     LEFT JOIN review_gate g ON g.id = (
                         SELECT id FROM review_gate WHERE doc_id = d.doc_id
                          ORDER BY id DESC LIMIT 1)
                     LEFT JOIN review_item r ON r.target_kind = 'document'
                          AND r.target_id = d.doc_id AND r.base_version = d.version
                    GROUP BY d.doc_id""", (json.dumps(versions), whole_anchor)).fetchall()
        return {row["doc_id"]: row for row in rows}

    def get_gate(self, gate_id: int) -> sqlite3.Row | None:
        with get_conn() as conn:
            return conn.execute("SELECT * FROM review_gate WHERE id = ?",
                                (gate_id,)).fetchone()

    # ---------- 签字 ----------
    def signs(self, target_kind: str, target_id: int,
              base_version: str | None = None) -> list[sqlite3.Row]:
        sql = """SELECT r.*, u.display_name AS signed_by_name
                   FROM review_item r
                   LEFT JOIN app_user u ON u.id = r.signed_by
                  WHERE r.target_kind = ? AND r.target_id = ?"""
        args: list = [target_kind, target_id]
        if base_version is not None:
            sql += " AND r.base_version = ?"
            args.append(base_version)
        sql += " ORDER BY r.id"
        with get_conn() as conn:
            return conn.execute(sql, args).fetchall()

    def upsert_sign(self, *, project_id: int, target_kind: str, target_id: int,
                    gate_id: int | None, base_version: str, anchor: str,
                    decision: str, note: str, user_id: int,
                    artifact_sha256_json: str | None = None) -> sqlite3.Row:
        """同一对象、同一版、同一锚点改判：UNIQUE 冲突时更新，不叠第二条。"""
        if target_kind == JOB and artifact_sha256_json is None:
            # 内部调用也必须留下凭据。只对本次写入且版本一致的签字计算，禁止追认历史。
            import jobfiles
            from artifact_fingerprint import fingerprint

            with get_conn() as conn:
                job = conn.execute("SELECT result_paths_json FROM job WHERE id=? AND project_id=?",
                                   (target_id, project_id)).fetchone()
            if job:
                proof = fingerprint(jobfiles.artifacts(job["result_paths_json"]), verify=True)
                if proof.version == base_version:
                    artifact_sha256_json = proof.encoded
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO review_item
                   (project_id, target_kind, target_id, gate_id, base_version,
                    anchor, decision, note, signed_by, artifact_sha256_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(target_kind, target_id, base_version, anchor) DO UPDATE SET
                       gate_id = excluded.gate_id,
                       artifact_sha256_json = excluded.artifact_sha256_json,
                       decision = excluded.decision,
                       note = excluded.note,
                       signed_by = excluded.signed_by,
                       signed_at = datetime('now','localtime')""",
                (project_id, target_kind, target_id, gate_id, base_version, anchor,
                 decision, note, user_id, artifact_sha256_json))
            return conn.execute(
                """SELECT r.*, u.display_name AS signed_by_name
                     FROM review_item r LEFT JOIN app_user u ON u.id = r.signed_by
                    WHERE r.target_kind = ? AND r.target_id = ?
                      AND r.base_version = ? AND r.anchor = ?""",
                (target_kind, target_id, base_version, anchor)).fetchone()

    def counts(self, target_kind: str, target_id: int, base_version: str) -> dict:
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT decision, COUNT(*) AS n FROM review_item
                    WHERE target_kind = ? AND target_id = ? AND base_version = ?
                    GROUP BY decision""",
                (target_kind, target_id, base_version)).fetchall()
        out = {"approved": 0, "rejected": 0, "returned": 0}
        out.update({row["decision"]: row["n"] for row in rows})
        return out

    def signer_counts(self, project_ids: list[int] | None) -> list[dict]:
        """谁签了几次、各结论几条（按签字人与结论分组）。

        与 `decision_counts` 同一纪律：只数真存在的签字行。**不在此处合成"通过率"**——
        签得少可能只是这一轮没轮到那个人，把它读成质量高低是平台说不清的事。
        """
        args: list[int] = []
        if project_ids is None:
            where = "1"
        elif not project_ids:
            where = "0"
        else:
            marks = ",".join("?" for _ in project_ids)
            where, args = f"project_id IN ({marks})", list(project_ids)
        with get_conn() as conn:
            rows = conn.execute(
                f"""SELECT r.signed_by AS user_id, u.display_name AS name,
                          r.decision, COUNT(*) AS n
                     FROM review_item r LEFT JOIN app_user u ON u.id = r.signed_by
                     WHERE {where}
                     GROUP BY r.signed_by, u.display_name, r.decision
                     ORDER BY r.signed_by, r.decision""", args).fetchall()
        return [dict(row) for row in rows]

    def decision_counts(self, project_ids: list[int] | None) -> list[dict]:
        """签字结论的分布（P2 质量分析的读数出口）：按 档别 × 结论 数条数。

        只数 `review_item` 里真存在的行——**没签过的那部分不在这里出现**，
        "还差多少没审"由作业状态那一份事实回答（`jobs.stats_for_projects`），
        两边各说各的，不在这里合成一个"通过率"骗人的数。
        """
        args: list[int] = []
        if project_ids is None:
            where = "1"
        elif not project_ids:
            where = "0"
        else:
            marks = ",".join("?" for _ in project_ids)
            where, args = f"project_id IN ({marks})", list(project_ids)
        with get_conn() as conn:
            rows = conn.execute(
                f"""SELECT target_kind, decision, COUNT(*) AS n
                      FROM review_item WHERE {where}
                     GROUP BY target_kind, decision
                     ORDER BY target_kind, decision""", args).fetchall()
        return [dict(r) for r in rows]

    def delete_for_document(self, conn, doc_id: int) -> None:
        """删文档时清掉它的签字。

        为什么要在代码里删：`target_id` 是多态列，建不了外键，也就没有 CASCADE
        （0025 之前这一条是 `doc_id REFERENCES document ON DELETE CASCADE` 白送的）。
        调用方 `repositories/documents.delete()` 已经握着一条开着的连接，
        所以这里收 `conn` 而不是自己再开一条——文档行与签字必须在同一个事务里走，
        否则文档删了、签字还在，就成了指向空气的审核记录。
        """
        conn.execute(
            "DELETE FROM review_item WHERE target_kind = 'document' AND target_id = ?",
            (doc_id,))

    # ---------- 产物审核队列（关键帧／镜头视频） ----------
    def job_queue(self, project_id: int, limit: int | None = None,
                  episode_id: int | None = None) -> list[sqlite3.Row]:
        """这个项目里"可以被人审"的作业：已成功、是图像或视频、产物清单非空。

        默认不截断 200 条（避免较早的未签作业被 200 条更新的已签作业挤出列表），
        同时支持可选 episode_id 筛选与显式 limit 分页。
        """
        where = f"j.project_id = ? AND {_JOB_QUEUE_WHERE}"
        args: list = [project_id]
        if episode_id is not None:
            where += " AND j.episode_id = ?"
            args.append(int(episode_id))
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT ?"
            args.append(max(int(limit), 1))
        with get_conn() as conn:
            return conn.execute(
                f"""SELECT {_JOB_QUEUE_COLUMNS}
                     {_JOB_QUEUE_FROM}
                    WHERE {where}
                    ORDER BY j.id DESC{limit_sql}""",
                args).fetchall()

    def artifact_window(self, project_ids: list[int], anchor: str,
                        limit: int = 200) -> list[sqlite3.Row]:
        """先分项目截取最近的可审作业，再连整条签字。多版本不能挤占窗口。"""
        ids = sorted(set(project_ids))
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with get_conn() as conn:
            return conn.execute(
                f"""WITH recent AS (
                        SELECT j.id AS job_id, j.project_id, j.result_paths_json,
                               ROW_NUMBER() OVER (PARTITION BY j.project_id ORDER BY j.id DESC) AS rn
                          FROM job j
                         WHERE j.project_id IN ({marks}) AND {_JOB_QUEUE_WHERE}
                     )
                     SELECT q.job_id, q.project_id, q.result_paths_json, r.base_version,
                            r.anchor, r.artifact_sha256_json
                       FROM recent q
                       LEFT JOIN review_item r ON r.target_kind='job' AND r.target_id=q.job_id
                                              AND r.project_id=q.project_id AND r.anchor=?
                      WHERE q.rn <= ?""", [*ids, anchor, min(max(limit, 1), 200)]).fetchall()

    def _signs_for(self, project_id: int, target_kind: str,
                   target_ids: list[int]) -> list[sqlite3.Row]:
        """批量取一批目标的签字。空列表直接回空，不拼出 `IN ()` 那种语法错误。

        文档与产物两档共用这一条：两边的"当前版本有没有签"是同一套判定，
        差别只在版本令牌怎么算（正文 sha256 / 产物清单摘要），那是 services 的事。
        """
        if not target_ids:
            return []
        marks = ",".join("?" for _ in target_ids)
        with get_conn() as conn:
            return conn.execute(
                f"""SELECT r.*, u.display_name AS signed_by_name
                      FROM review_item r
                      LEFT JOIN app_user u ON u.id = r.signed_by
                     WHERE r.project_id = ? AND r.target_kind = ?
                       AND r.target_id IN ({marks})
                     ORDER BY r.id""",
                [project_id, target_kind, *target_ids]).fetchall()

    def signs_by_targets(self, target_kind: str,
                         target_ids: list[int] | set[int]) -> dict[int, list[sqlite3.Row]]:
        """按目标 id 分组的签字，一条 SQL 打完一批。

        与 `_signs_for` 的差别只有一个：**不按项目筛**。
        「资产改动影响哪些镜头」引用的可能是全局池里的资产，命中镜头会跨项目，
        按项目过滤的那条批量口在这儿用不上——但"一次问齐"这条纪律不能跟着松。
        """
        ids = sorted({int(i) for i in target_ids})
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        with get_conn() as conn:
            rows = conn.execute(
                f"""SELECT r.*, u.display_name AS signed_by_name
                      FROM review_item r
                      LEFT JOIN app_user u ON u.id = r.signed_by
                     WHERE r.target_kind = ? AND r.target_id IN ({marks})
                     ORDER BY r.id""",
                [target_kind, *ids]).fetchall()
        grouped: dict[int, list[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(int(row["target_id"]), []).append(row)
        return grouped

    def signs_for_jobs(self, project_id: int, job_ids: list[int]) -> list[sqlite3.Row]:
        return self._signs_for(project_id, self.JOB, job_ids)

    def signs_for_documents(self, project_id: int,
                            doc_ids: list[int]) -> list[sqlite3.Row]:
        """首页工作台要一次问清"这些文档里哪几份签过"，不能一份一份查。"""
        return self._signs_for(project_id, self.DOCUMENT, doc_ids)


reviews = ReviewRepository()
