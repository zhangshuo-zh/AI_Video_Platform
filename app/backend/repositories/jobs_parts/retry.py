from __future__ import annotations

import sqlite3
import uuid
from enum import Enum

from job_media import is_composition, is_splice
from .common import JobStateConflict
from db import get_conn, transaction


class _InstanceDefault(Enum):
    KEEP = "keep"


class JobsRetryMixin:

    def unavailable_retry_candidates(self, project_id: int) -> list[sqlite3.Row]:
        with get_conn() as conn:
            return conn.execute(
                """SELECT * FROM job WHERE project_id = ? AND status = 'failed'
                     AND error_code = 'adapter_unavailable' AND superseded_by_job_id IS NULL
                   ORDER BY id ASC""", (project_id,)).fetchall()

    def failed_retry_candidates(self, project_id: int, *, capability: str | None = None,
                                job_ids: list[int] | None = None) -> list[sqlite3.Row]:
        sql = """SELECT * FROM job WHERE project_id = ? AND status = 'failed'
                   AND superseded_by_job_id IS NULL"""
        args: list[object] = [project_id]
        if capability:
            sql += " AND capability = ?"
            args.append(capability)
        if job_ids is not None:
            clean_ids = [int(jid) for jid in job_ids if int(jid) > 0]
            if not clean_ids:
                return []
            placeholders = ",".join("?" for _ in clean_ids)
            sql += f" AND id IN ({placeholders})"
            args.extend(clean_ids)
        sql += " ORDER BY id ASC"
        with get_conn() as conn:
            return conn.execute(sql, tuple(args)).fetchall()

    def retry(self, original: sqlite3.Row, created_by: int | None,
              *, confirm_uncertain: bool = False,
              composition_prompt: str | None = None,
              engine_instance_id: int | None | _InstanceDefault = _InstanceDefault.KEEP) -> sqlite3.Row:
        """重试＝新建一行，原行的日志／成本／错误一个字段都不动。

        三件事顺手补上（P0）：
        - `attempt` 终于写起来了。它不是执行次数计数器，而是"这一串里的第几枪"，
          界面上要能说出"这已经是第 4 次预计计费"，而不是摆 4 条互不相干的待核对。
        - 原行记下 `superseded_by_job_id`。没有这一位，重试链只能从新行往回找，
          人看成本账时看不出"哪几笔其实是同一件事"。
        - **`source_version` 必须跟着继承**。这一列记的是"这条产物是按哪一版
          分镜／资产渲染的"，而重试复制的正是原来那份提示词快照——渲染依据没变，
          指纹却留成空串的话，`job_source_stale()` 按口径把空串当"旧作业，不判过期"，
          改过剧本再重试就会把旧素材洗成新素材：分镜不贴「源已变」，成片前置检查
          也放行。继承而不是按当前分镜重算，是因为重算出来的那个"新"根本没被用过。
        """
        key = "retry-" + uuid.uuid4().hex
        cloud = original["execution_mode"] == "cloud"
        billable = "pending_reconciliation" if cloud and original["unit_price_micros"] is not None \
            else "not_billable"
        # 整段放进 `transaction()`（`BEGIN IMMEDIATE`，写锁一开始就拿到）：
        # "有没有已存在的重试行" 与 "插一条新行" 之间不能有窗口，否则两个
        # 并发重试各看各的、各插一条。`transaction()` 里所有 `get_conn()`
        # 借用同一条连接，所以下面不需要再开第二个。
        with transaction() as conn:
            # **先确认"这一条还没被重试过"，再建新行**（2026-11-08，P1 幂等）。
            #
            # 原来是"先 INSERT 新作业、再 UPDATE 原行"，而那条 UPDATE 的条件是
            # `superseded_by_job_id IS NULL`——它只能阻止**第二次回写**，
            # 拦不住第二次 INSERT。于是用户对同一条 failed 作业快速双击、或者
            # 「批量重试」与单条重试并发时，库里会真真切切多出两条 attempt=2
            # 的排队作业，worker 把两条都领走、跑两遍模型（云端就是两笔钱）。
            #
            # `BEGIN IMMEDIATE` 让"查 + 插 + 回写"落在同一个写事务里，
            # 两个并发的重试因此会串行：后来那一个在 `existing` 这一步就看见
            # 前一个建好的新行，直接把它返回。用户看到的是"同一条重试"，
            # 而不是又排了一件活。
            #
            # 为什么不用 `superseded_by_job_id = -1` 占位：那一列有
            # `REFERENCES job(id)` 外键（0020），写一个不存在的 id 会直接
            # FOREIGN KEY constraint failed。
            existing = conn.execute(
                """SELECT * FROM job WHERE retry_of_job_id = ?
                    ORDER BY id DESC LIMIT 1""",
                (original["id"],)).fetchone()
            if existing is not None:
                if composition_prompt:
                    raise JobStateConflict("重试作业关联异常，请回成片中心核对")
                if existing["project_id"] != original["project_id"] or existing["id"] <= original["id"]:
                    raise JobStateConflict("重试记录关联异常，请先核实原作业")
                return existing
            if original["superseded_by_job_id"] is not None:
                raise JobStateConflict("后续作业关联异常，请先核实原作业")
            if is_composition(original) and not composition_prompt:
                raise JobStateConflict("成片重试必须同时创建对应版本")
            if engine_instance_id is _InstanceDefault.KEEP:
                orig_inst = original["engine_instance_id"] if "engine_instance_id" in original.keys() else None
                if orig_inst is not None:
                    active = conn.execute(
                        "SELECT id FROM engine_instance WHERE id = ? AND enabled = 1",
                        (int(orig_inst),),
                    ).fetchone()
                    if active is None:
                        latest = conn.execute(
                            "SELECT id FROM engine_instance WHERE engine_code = ? AND enabled = 1 ORDER BY id DESC LIMIT 1",
                            (str(original["provider_code"]),),
                        ).fetchone()
                        next_instance_id = int(latest["id"]) if latest is not None else None
                    else:
                        next_instance_id = int(orig_inst)
                else:
                    next_instance_id = None
            else:
                next_instance_id = engine_instance_id
            cur = conn.execute(
                """INSERT INTO job
                       (project_id, episode_id, shot_id, capability, kind, execution_mode,
                        provider_code, model_code, adapter_version, prompt_snapshot,
                        params_json, input_refs_json, status, priority, idempotency_key,
                        retry_of_job_id, attempt, user_confirmed_cloud, quantity, unit,
                        unit_price_micros, cost_micros, currency, pricing_snapshot_json,
                        billable_status, source_version, created_by, engine_instance_id, segment_source_json, source_inputs_json, rework_of_job_id)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (original["project_id"], original["episode_id"], original["shot_id"],
                     original["capability"], original["kind"], original["execution_mode"],
                     original["provider_code"], original["model_code"],
                     original["adapter_version"], composition_prompt or original["prompt_snapshot"],
                     original["params_json"], original["input_refs_json"],
                     original["priority"], key, original["id"],
                     int(original["attempt"] or 1) + 1,
                     original["user_confirmed_cloud"], original["quantity"],
                     original["unit"], original["unit_price_micros"],
                     original["cost_micros"], original["currency"],
                     original["pricing_snapshot_json"], billable,
                     original["source_version"] if "source_version" in original.keys() else "",
                     created_by, next_instance_id, original["segment_source_json"], original["source_inputs_json"],
                     original["rework_of_job_id"] if is_splice(original) else None),
                )
            conn.execute(
                """UPDATE job SET superseded_by_job_id = ?,
                          updated_at = datetime('now','localtime')
                    WHERE id = ? AND superseded_by_job_id IS NULL""",
                (cur.lastrowid, original["id"]))
            if confirm_uncertain and original["provider_code"] == "comfyui":
                import jobfiles
                flag = jobfiles.job_dir(int(cur.lastrowid)) / "outputs" / "comfyui-confirmed-resubmit.flag"
                flag.parent.mkdir(parents=True, exist_ok=True)
                flag.write_text("1", encoding="utf-8")
            return conn.execute("SELECT * FROM job WHERE id = ?",
                                (cur.lastrowid,)).fetchone()


    def retry_chain(self, job_id: int) -> list[sqlite3.Row]:
        """一次查询同项目的双向重试链。只沿递增 ID 前进，坏链不得循环或跨项目。"""
        with get_conn() as conn:
            return conn.execute(
                """WITH RECURSIVE ancestors(id) AS (
                       SELECT id FROM job WHERE id=?
                       UNION ALL
                       SELECT p.id FROM ancestors a JOIN job c ON c.id=a.id
                         JOIN job p ON p.id=c.retry_of_job_id AND p.id<c.id
                           AND p.project_id IS c.project_id AND p.superseded_by_job_id=c.id
                   ), chain(id) AS (
                       SELECT min(id) FROM ancestors
                       UNION ALL
                       SELECT c.id FROM chain a JOIN job p ON p.id=a.id
                         JOIN job c ON c.id=p.superseded_by_job_id AND c.id>p.id
                           AND c.project_id IS p.project_id AND c.retry_of_job_id=p.id
                   )
                   SELECT * FROM job WHERE id IN (SELECT id FROM chain) ORDER BY id""",
                (job_id,)).fetchall()

    def retry_count(self, job_id: int) -> int:
        """这条作业之后已经被重试过几枪（不含自己）。"""
        with get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM job WHERE retry_of_job_id = ?",
                (job_id,)).fetchone()
        return int(row["n"] or 0)
