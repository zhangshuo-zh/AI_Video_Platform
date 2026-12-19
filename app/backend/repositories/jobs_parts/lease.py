from __future__ import annotations

from contextlib import nullcontext
import json
import sqlite3
import time

import lease_clock

from config import RESOURCE_CLASSES, WORKER_ONLINE_SECONDS, effective_worker_limits
from db import get_conn

from .common import CLEAR_LEASE_SQL, EXPIRED_LEASE_SQL, RESOURCE_CLASS_SQL, SET_LEASE_SQL, _loads


def _lease_args(seconds: int):
    delta = f"{int(seconds):+d} seconds"
    return delta, delta, lease_clock.BOOT_ID, int(seconds)


class JobsLeaseMixin:

    # ---------- 领取与执行 ----------
    def claim_next(self, worker_id: str, lease_seconds: int,
                   limits: dict | None = None) -> sqlite3.Row | None:
        """原子领取一条 queued。返回 None＝没有可领的，或并发槽位都占着。

        并发按**资源类**算，不按 worker 算：视频模型同时只跑一条（显存），
        图像／文本／音频／成片各有一条槽。默认全局 1、每类 1，与单 worker
        时代完全一致；要并行就在 `limits` 里抬上限，并且真的多开 worker
        进程——一个进程仍然只跑一条作业，这一点没有被"并发"改掉。

        `limits` = `{"global": 2, "per": {"video": 1, "image": 1, ...}}`。
        没给的类沿用配置默认值；0 表示这一类暂时不接活。
        """
        limits = effective_worker_limits(limits)
        max_global = limits["global"]
        if max_global == 0:
            return None
        per = limits["per"]
        with get_conn() as conn:
            # 空队列只读。探测后新来的作业由下轮领取；命中后在写锁内重查名额和候选。
            if conn.execute("SELECT 1 FROM job WHERE status = 'queued' LIMIT 1").fetchone() is None:
                return None
            conn.execute("BEGIN IMMEDIATE")
            # 这里**不看租约是否过期**：租约过期只说明"上一个 worker 大概没了"，
            # 不等于这条作业已经收尾。先让 recover_stale 把它收成 failed(worker_lost)，
            # 再领下一条；否则会出现"过期但还挂着 running"的窗口里领进第二条同资源
            # 作业，同一时刻两个任务抢同一份显存——这条硬约束不能靠时间窗口赌。
            active_rows = conn.execute(
                f"""SELECT {RESOURCE_CLASS_SQL} AS cls, COUNT(*) AS n
                      FROM job
                     WHERE status IN ('starting','running','cancel_requested')
                     GROUP BY cls"""
            ).fetchall()
            active = {row["cls"]: int(row["n"]) for row in active_rows}
            if sum(active.values()) >= max_global:
                return None
            # **把资源类过滤下推到 SQL**（2026-11-08 基准测出的热点）。
            #
            # 原来是 `SELECT id, <cls> FROM job WHERE status='queued'` 全量 fetchall，
            # 再在 Python 里 `next(...)` 挑第一条——基准实测每轮读 **1003 行**，
            # 而 worker 轮询是**一秒一次**。积压越多，每秒白读的行越多。
            #
            # 改法分两步，都还在同一个 `BEGIN IMMEDIATE` 里：
            #   ① 先按上面已经查到的 `active` 算出"哪些资源类还有空槽位"；
            #      一个都没有就直接返回（与原来 `row is None` 同一条出口）。
            #   ② 只在这些类里 `LIMIT 1` 取一条，排序保持
            #      `priority DESC, queued_at, id`（与原来完全一致）。
            #
            # 为什么要用两个查询而不是一条更聪明的 SQL：`per` 是按类给的字典，
            # 拼成 `CASE`/`IN` 都可以，但"某一类 quota=0 就别取"这件事在 SQL 里
            # 要写成 `cls NOT IN (…)`，而 `cls` 本身是个 CASE 表达式，重复展开
            # 三次既难读也容易写错。分两步的语义与原来逐字对应，更好核对。
            free_classes = [cls for cls in RESOURCE_CLASSES
                            if active.get(cls, 0) < int(per.get(cls, 1))]
            if not free_classes:
                return None
            marks = ",".join("?" * len(free_classes))
            row = conn.execute(
                f"""SELECT id, {RESOURCE_CLASS_SQL} AS cls
                      FROM job
                     WHERE status = 'queued'
                       AND {RESOURCE_CLASS_SQL} IN ({marks})
                     ORDER BY priority DESC, queued_at, id
                     LIMIT 1""",
                free_classes,
            ).fetchone()
            if row is None:
                return None
            cur = conn.execute(
                f"""UPDATE job SET status = 'starting', worker_id = ?,
                          started_at = datetime('now','localtime'),
                          {SET_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE id = ? AND status = 'queued'""",
                (worker_id, *_lease_args(lease_seconds), row["id"]),
            )
            if cur.rowcount != 1:
                return None
            # 必须用同一个连接读回：另一个连接看不到这里还没提交的 UPDATE
            return conn.execute("SELECT * FROM job WHERE id = ?", (row["id"],)).fetchone()


    def renew(self, job_id: int, worker_id: str, lease_seconds: int) -> bool:
        """续租并报告是否仍持有在途作业。"""
        with get_conn() as conn:
            return conn.execute(
                f"""UPDATE job SET {SET_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE id = ? AND worker_id = ?
                      AND status IN ('starting','running','cancel_requested')
                      AND NOT {EXPIRED_LEASE_SQL}""",
                (*_lease_args(lease_seconds), job_id, worker_id),
            ).rowcount == 1


    def renew_running(self, job_id: int, worker_id: str, seconds: int) -> bool:
        """成片阶段边界：仅当前持有者可续有效租约，取消请求立即关闸。"""
        with get_conn() as conn:
            return conn.execute(
                f"""UPDATE job SET {SET_LEASE_SQL}
                    WHERE id = ? AND worker_id = ? AND status = 'running'
                      AND NOT {EXPIRED_LEASE_SQL}""",
                (*_lease_args(seconds), job_id, worker_id)).rowcount == 1

    def set_running(self, job_id: int, worker_id: str, *, log_path: str | None = None) -> bool:
        with get_conn() as conn:
            return conn.execute(
                f"""UPDATE job SET status = 'running', log_path = COALESCE(?,log_path),
                          updated_at = datetime('now','localtime')
                    WHERE id = ? AND worker_id = ? AND status = 'starting'
                      AND NOT {EXPIRED_LEASE_SQL}""",
                (log_path, job_id, worker_id),
            ).rowcount == 1


    def recover_stale(self) -> dict:
        """启动时收拾"上一个 worker 没来得及收尾"的作业。

        判据是租约过期，不是进程号：PID 会被复用，租约时间不会。

        云端那条多一个分支：已进入 running 或已有请求 ID 的作业不能直接算 failed。
        回执可能在落库前丢失；没有请求 ID 不能证明供应商未受理。
        供应商那边可能已经建了任务、甚至已经计了费；failed 的默认建议是重试，
        而那正好可能造成第二次调用。这里把它挂成 needs_attention，交给人核对。
        """
        with get_conn() as conn:
            # 每个 worker 都会轮询。只有存在过期在途作业时才进入写事务，
            # 后续 UPDATE 继续检查租约：探测后被续租或收尾的行不会被改写。
            if conn.execute(
                f"""SELECT 1 FROM job
                     WHERE status IN ('starting','running','cancel_requested')
                       AND {EXPIRED_LEASE_SQL}
                     LIMIT 1"""
            ).fetchone() is None:
                return {"failed": 0, "cancelled": 0, "needs_attention": 0}
            attention = conn.execute(
                f"""UPDATE job SET status = 'needs_attention',
                          error_code = 'worker_lost',
                          error_message = 'worker 退出时这条云端作业还在执行，且供应商任务可能已建立；请先核对账单。',
                          attention_reason = 'worker 中断，云端调用结果未知',
                          finished_at = datetime('now','localtime'),
                          {CLEAR_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE status IN ('starting','running')
                      AND execution_mode = 'cloud'
                      AND (provider_request_id IS NOT NULL OR status = 'running')
                      AND {EXPIRED_LEASE_SQL}"""
            ).rowcount
            failed = conn.execute(
                f"""UPDATE job SET status = 'failed', error_code = 'worker_lost',
                          error_message = 'worker 退出时这条作业还在执行；可以重试。',
                          finished_at = datetime('now','localtime'),
                          {CLEAR_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE status IN ('starting','running')
                      AND {EXPIRED_LEASE_SQL}"""
            ).rowcount
            # 取消意愿不能证明供应商未受理；此状态也不保留取消前是
            # starting 还是 running。租约失效后，即使请求 ID 缺失也先核对。
            attention_cancelled = conn.execute(
                f"""UPDATE job SET status = 'needs_attention',
                          error_code = 'worker_lost',
                          error_message = '取消请求还没生效、worker 就退出了，且供应商任务可能已建立；请先核对账单。',
                          attention_reason = 'worker 中断，云端调用结果未知',
                          finished_at = datetime('now','localtime'),
                          {CLEAR_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE status = 'cancel_requested'
                      AND execution_mode = 'cloud'
                      AND {EXPIRED_LEASE_SQL}"""
            ).rowcount
            cancelled = conn.execute(
                f"""UPDATE job SET status = 'cancelled', error_code = 'cancelled',
                          error_message = '取消请求时 worker 已退出',
                          finished_at = datetime('now','localtime'),
                          {CLEAR_LEASE_SQL},
                          updated_at = datetime('now','localtime')
                    WHERE status = 'cancel_requested'
                      AND {EXPIRED_LEASE_SQL}"""
            ).rowcount
        return {"failed": failed, "cancelled": cancelled,
                "needs_attention": attention + attention_cancelled}


    # 上次清理久未心跳行的时间（monotonic 秒）；`None` = 本次进程还没清过。
    # **不能用 0.0 当"从没清过"**（2026-11-11 实测抓到的真 bug）：
    # 判据是 `now - _last_prune >= 3600`，而 `time.monotonic()` 是**开机以来的
    # 秒数**，不是 epoch。机器刚重启时它可能只有几百秒，于是
    # `now - 0.0 < 3600` 成立 ⇒ **开机后第一个小时内一次都不清**。
    # 后果：重启后紧跟着的那些"7 天没心跳"的行会在表里多躺最多一小时；
    # 面板上的死节点也就多显示一小时。`None` 明确表达"从没清过 ⇒ 立刻清"。
    _last_prune: float | None = None

    def heartbeat(self, worker_id: str, pid: int, current_job_id: int | None,
                  version: str, *, limits: dict | None = None,
                  resources: dict | None = None) -> None:
        """写一份心跳：worker_node 记这个进程，worker_state 保留"最近一次"镜像。

        `limits`/`resources` 只在启动时或作业收尾时给；中间续租传 None 时
        保留上一份（COALESCE），别让槽位说明被空值擦掉。
        """
        limits_json = json.dumps(limits, ensure_ascii=False, sort_keys=True) if limits is not None else None
        resources_json = json.dumps(resources, ensure_ascii=False, sort_keys=True) if resources is not None else None
        host = (worker_id or "").split(":", 1)[0]
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO worker_node
                       (worker_id, pid, host, started_at, heartbeat_at,
                        current_job_id, version, limits_json, resources_json)
                   VALUES (:worker_id, :pid, :host, datetime('now','localtime'),
                           datetime('now','localtime'), :current_job_id, :version,
                           COALESCE(:limits_json, '{}'), COALESCE(:resources_json, '{}'))
                   ON CONFLICT(worker_id) DO UPDATE SET
                       pid = excluded.pid,
                       heartbeat_at = excluded.heartbeat_at,
                       current_job_id = excluded.current_job_id,
                       version = excluded.version,
                       limits_json = COALESCE(:limits_json, worker_node.limits_json),
                       resources_json = COALESCE(:resources_json, worker_node.resources_json)""",
                {"worker_id": worker_id, "pid": pid, "host": host, "current_job_id": current_job_id,
                 "version": version, "limits_json": limits_json, "resources_json": resources_json},
            )
            # 面板只关心近几天的进程；删除久未心跳的行，不让表无限长。
            #
            # **但不必每次心跳都删**（2026-11-09 外部审查第 11 条）。
            # 心跳 2 秒一次，这条 DELETE 于是每小时跑 1800 遍，而它要清的是
            # "7 天没心跳"的行——正常情况下永远是 0 行，等于拿着写锁空转。
            # 实测 heartbeat 2.556 ms/次。
            # 改成一小时清一回：最多晚一小时看到旧行消失，没有任何界面
            # 依赖"它必须在这一拍消失"。
            now = time.monotonic()
            # `None`＝本进程还没清过，第一拍就清（见类属性的注释）。
            if self._last_prune is None or now - self._last_prune >= 3600:
                self._last_prune = now
                conn.execute(
                    """DELETE FROM worker_node
                        WHERE heartbeat_at < datetime('now','localtime','-7 days')"""
                )
            conn.execute(
                """INSERT INTO worker_state (id, worker_id, pid, started_at,
                                             heartbeat_at, current_job_id, version)
                   VALUES (1, ?, ?, datetime('now','localtime'),
                           datetime('now','localtime'), ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       worker_id = excluded.worker_id,
                       pid = excluded.pid,
                       started_at = CASE WHEN worker_state.worker_id = excluded.worker_id
                                         THEN worker_state.started_at
                                         ELSE excluded.started_at END,
                       heartbeat_at = excluded.heartbeat_at,
                       current_job_id = excluded.current_job_id,
                       version = excluded.version""",
                (worker_id, pid, current_job_id, version),
            )


    def mark_offline(self, *, worker_id: str | None = None,
                     pid: int | None = None, host: str | None = None,
                     offline_seconds: int = 3600) -> None:
        """把本次退出的在线心跳和兼容镜像同时标离线，保留历史节点。

        清空的是心跳展示指针。作业归属、日志和租约仍在 job 表，recover_stale
        只按作业的租约与状态处理。PID 路径排除离线历史，防止 PID 复用误改旧行。
        """
        window = f"-{WORKER_ONLINE_SECONDS} seconds"
        offset = f"-{max(WORKER_ONLINE_SECONDS + 1, int(offline_seconds))} seconds"
        if worker_id:
            node_match = mirror_match = "worker_id = ?"
            identity: tuple[str | int, ...] = (worker_id,)
        elif pid is not None and host:
            node_match = "pid = ? AND host = ?"
            mirror_match = "pid = ? AND substr(worker_id, 1, instr(worker_id, ':') - 1) = ?"
            identity = (int(pid), host)
        else:
            return

        with get_conn() as conn:
            now = conn.execute("SELECT datetime('now','localtime')").fetchone()[0]
            for table, match in (("worker_node", node_match), ("worker_state", mirror_match)):
                conn.execute(
                    f"""UPDATE {table}
                           SET heartbeat_at = datetime(?, ?), current_job_id = NULL
                         WHERE {match}
                           AND heartbeat_at BETWEEN datetime(?, ?) AND ?""",
                    (now, offset, *identity, now, window, now),
                )

    def workers(self, online_seconds: int, *, conn: sqlite3.Connection | None = None) -> list[dict]:
        """所有登记过的 worker 进程（最近的在前），带"现在还活着吗"。"""
        with (get_conn() if conn is None else nullcontext(conn)) as db:
            rows = db.execute(
                """SELECT worker_id, pid, host, started_at, heartbeat_at,
                          current_job_id, version, limits_json, resources_json,
                          CAST(strftime('%s','now','localtime')
                               - strftime('%s', heartbeat_at) AS INTEGER)
                              AS age_seconds
                     FROM worker_node
                    ORDER BY heartbeat_at DESC, id DESC"""
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            age = item.get("age_seconds")
            item["online"] = age is not None and 0 <= age <= online_seconds
            item["limits"] = _loads(item.pop("limits_json", "") or "{}")
            item["resources"] = _loads(item.pop("resources_json", "") or "{}")
            out.append(item)
        return out


    def worker_state(self, *, conn: sqlite3.Connection | None = None) -> sqlite3.Row | None:
        with (get_conn() if conn is None else nullcontext(conn)) as db:
            return db.execute("SELECT * FROM worker_state WHERE id = 1").fetchone()
