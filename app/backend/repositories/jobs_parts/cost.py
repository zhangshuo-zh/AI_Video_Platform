from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from job_media import SPLICE_MODEL
from db import read_snapshot

from .common import BILLABLE_AMOUNT, BILLABLE_WHERE
from .recovery import read_recovery


def _resource_number(path: str) -> str:
    """Guard legacy JSON before extraction and retain bounded numeric metrics only."""
    value = f"json_extract(resources_json, '$.{path}')"
    return (f"CASE WHEN json_valid(resources_json) THEN CASE "
            f"WHEN typeof({value}) IN ('integer','real') AND {value} BETWEEN 0 AND 1e15 "
            f"THEN {value} END END")


def _billing_summary(conn: sqlite3.Connection, where: str, args: list[int]) -> dict:
    """金额与未定价数须来自同一份账目快照，项目范围由仓储的 _scope 生成。"""
    rows = conn.execute(
        f"""SELECT currency, capability, billable_status,
                   SUM({BILLABLE_AMOUNT}) AS total, COUNT(*) AS n
              FROM job
             WHERE {where}
               AND {BILLABLE_WHERE}
             GROUP BY currency, capability, billable_status
             ORDER BY currency, capability""", args).fetchall()
    return {"rows": [dict(r) for r in rows], **_billing_counts(conn, where, args)}


def _billing_counts(conn: sqlite3.Connection, where: str, args: list[int]) -> dict[str, int]:
    """三种读数允许重叠。缺价也可能在待对账中，不能只加有金额的币种桶。"""
    counts = conn.execute(
        f"""SELECT COUNT(*) FILTER (WHERE status='needs_attention') AS result_attention,
                   COUNT(*) FILTER (WHERE execution_mode='cloud'
                                     AND billable_status='pending_reconciliation') AS pending_cloud,
                   COUNT(*) FILTER (WHERE execution_mode='cloud' AND
                       ({BILLABLE_AMOUNT} IS NULL OR NULLIF(TRIM(currency),'') IS NULL)) AS unpriced
              FROM job WHERE {where}""", args).fetchone()
    return dict(counts)


class JobsCostMixin:
    if TYPE_CHECKING:
        def _scope(self, project_ids: list[int] | None) -> tuple[str, list[int]]: ...

    def pipeline_timings(self, project_id: int, capability: str, provider: str,
                         model: str) -> list[int]:
        """同项目、同能力和本地模型的近期作业耗时，按阶段读，不按镜头读。"""
        with read_snapshot() as conn:
            rows = conn.execute(
                """SELECT elapsed_ms FROM job WHERE project_id=? AND capability=?
                   AND execution_mode='local' AND provider_code=? AND model_code=?
                   AND status='succeeded' AND elapsed_ms BETWEEN 1 AND 86400000
                   ORDER BY id DESC LIMIT 30""", (project_id, capability, provider, model))
            return [int(row[0]) for row in rows]

    def video_measurements(self, project_id: int):
        """最近 256 条同项目成功视频。逐条读取，避免同时加载数百份大节点图。"""
        with read_snapshot() as conn:
            yield from conn.execute("""
                SELECT id,engine_instance_id,provider_request_id,params_json,resources_json,
                       segment_source_json IS NOT NULL AS segment
                  FROM job WHERE project_id=? AND capability='video' AND status='succeeded'
                   AND execution_mode='local' AND provider_code='comfyui' AND model_code='comfyui-video'
                   AND resources_json IS NOT NULL AND json_valid(resources_json)
                 ORDER BY id DESC LIMIT 256""", (project_id,))

    def video_samples(self, project_id: int, *, route: tuple | None = None) -> list[dict]:
        """只投影计量字段。相同供应商任务多次取回仅计一次，先去重再按规格分组。"""
        clause = ""
        args: list = [project_id]
        if route:
            clause = "AND j.execution_mode=? AND j.provider_code=? AND j.model_code=? AND j.engine_instance_id IS ?"
            args.extend(route)
        with read_snapshot() as conn:
            rows = conn.execute(f"""
                WITH attempts AS (
                  SELECT j.id,j.execution_mode AS mode,j.provider_code AS provider,j.model_code AS model,
                         j.engine_instance_id AS instance_id,
                         CASE WHEN j.provider_code='comfyui' AND json_valid(j.resources_json)
                              THEN json_extract(j.resources_json,'$.generation.workflow') END AS workflow,
                         NULLIF({_resource_number("provider.comfy_metrics.execution_ms")},0) AS execution_ms,
                         j.elapsed_ms AS wall_ms,
                         CASE WHEN j.provider_code='ffmpeg' THEN 'splice'
                              WHEN j.segment_source_json IS NOT NULL THEN 'segment' ELSE 'whole' END AS operation,
                         CASE WHEN json_valid(j.params_json) THEN j.params_json ELSE '{{}}' END AS p,
                         i.hourly_price_micros AS rate,i.currency AS engine_currency,
                         j.currency,j.actual_cost_micros,j.cost_micros,j.billable_status,
                         {_resource_number("adapter_metrics.prompt_encode_s")} AS encode_s,
                         row_number() OVER (PARTITION BY j.provider_code,COALESCE(NULLIF(j.provider_request_id,''),j.id)
                                             ORDER BY j.actual_cost_micros IS NOT NULL DESC,j.id DESC) AS rn
                    FROM job j LEFT JOIN engine_instance i ON i.id=j.engine_instance_id
                   WHERE j.project_id=? AND j.capability='video' AND j.status='succeeded'
                     AND j.elapsed_ms>0 AND j.provider_code NOT IN ('local-import','mock')
                     AND (j.provider_code!='ffmpeg' OR j.model_code='{SPLICE_MODEL}')
                     AND (j.shot_id IS NOT NULL OR j.segment_source_json IS NOT NULL) {clause}
                ), samples AS (
                    SELECT *, CASE WHEN workflow IS NOT NULL THEN execution_ms ELSE wall_ms END AS elapsed_ms,
                           CASE WHEN workflow IS NOT NULL THEN workflow || ' · '
                                || coalesce(json_extract(p,'$.fps'),16) || ' fps'
                                || CASE WHEN workflow LIKE 'Wan %' THEN
                                   ' · ' || coalesce(json_extract(p,'$.steps'),20) || ' 步' ELSE '' END
                           END AS profile,
                           json_extract(p,'$.width') AS width,json_extract(p,'$.height') AS height,
                           json_extract(p,CASE WHEN operation='splice' THEN '$.frame_count' ELSE '$.frames' END) AS frames
                      FROM attempts WHERE rn=1
                )
                SELECT mode,provider,model,instance_id,operation,width,height,frames,rate,engine_currency,profile,
                       count(*) AS n,round(avg(elapsed_ms)) AS avg_ms,
                       sum(encode_s>1) AS cold,sum(encode_s<=1) AS warm,
                       avg(CASE WHEN encode_s>1 THEN encode_s END) AS cold_s,
                       avg(CASE WHEN encode_s<=1 THEN encode_s END) AS warm_s,
                       CASE WHEN count(DISTINCT currency)=1 AND count(currency)=count(*) THEN min(currency) END AS currency,
                       CASE WHEN count(actual_cost_micros)=count(*) THEN round(avg(actual_cost_micros)) END AS actual,
                       CASE WHEN count(cost_micros)=count(*) AND min(billable_status IN ('known','pending_reconciliation'))
                            THEN round(avg(cost_micros)) END AS quoted
                  FROM samples WHERE elapsed_ms>0 GROUP BY mode,provider,model,instance_id,operation,width,height,frames,profile
                 ORDER BY n DESC,mode,provider,model,instance_id,width,height,frames""", args)
            return [dict(row) for row in rows]

    def billing_counts(self, project_ids: list[int] | None) -> dict[str, int]:
        where, args = self._scope(project_ids)
        with read_snapshot() as conn:
            return _billing_counts(conn, where, args)

    def billing_summary(self, project_ids: list[int] | None) -> dict:
        """工作台只取金额，不重复扫描本地作业的资源 JSON 和提示词编码耗时。"""
        where, args = self._scope(project_ids)
        with read_snapshot() as conn:
            return _billing_summary(conn, where, args)

    def cost_summary(self, project_ids: list[int] | None) -> dict:
        """按币种 × 能力汇总。金额口径见 `BILLABLE_WHERE`，项目看板共用那一条。"""
        where, args = self._scope(project_ids)
        with read_snapshot() as conn:
            charges = _billing_summary(conn, where, args)
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM job WHERE {where}", args).fetchone()["n"]
            # `locals` 原来是把**全部本地作业**的 `elapsed_ms` + `resources_json`
            # 整表拉进 Python 再累加（2026-11-08 基准：全库 5503 行）。
            # 调用方（`routers/jobs.py`、`production.py`）要的其实是三件聚合值：
            # 总机时、总 CPU、峰值内存，外加"冷/热提示词耗时"的分档。
            # 现在把前三个下推成 SQL；冷热分档只需要 `prompt_encode_s` 一个数，
            # 用一个轻量查询取回（不再回传整块 resources_json）。
            agg = conn.execute(
                f"""SELECT COUNT(*) AS jobs,
                           SUM(COALESCE(elapsed_ms,
                                        {_resource_number("wall_ms")}, 0)) AS elapsed_ms,
                           SUM(COALESCE({_resource_number("cpu_ms")}, 0)) AS cpu_ms,
                           MAX(COALESCE({_resource_number("max_rss_kb")}, 0)) AS max_rss_kb
                      FROM job
                     WHERE {where} AND execution_mode = 'local'""", args).fetchone()
            # 冷热提示词：只取那一个数，没有它的行直接跳过（SQL 侧就过滤掉）
            encodes = conn.execute(
                f"""SELECT {_resource_number("adapter_metrics.prompt_encode_s")} AS encode_s
                      FROM job
                     WHERE {where} AND execution_mode = 'local'
                       AND encode_s IS NOT NULL""",
                args).fetchall()
        local_agg = {
            "jobs": int(agg["jobs"] or 0),
            "elapsed_ms": int(agg["elapsed_ms"] or 0),
            "cpu_ms": int(agg["cpu_ms"] or 0),
            "max_rss_kb": int(agg["max_rss_kb"] or 0),
        }
        return {**charges, "total_jobs": int(total or 0),
                # `locals` 保留旧形状（列表），但只装聚合结果——旧调用方按
                # `len(summary["locals"])` 数条数的写法会变，所以两个都给了：
                # `local_agg` 是推荐用法，`locals` 兼容旧读法。
                "local_agg": local_agg,
                "local_encodes": [float(r["encode_s"]) for r in encodes
                                  if r["encode_s"] is not None],
                "locals": [local_agg]}


    # ---------- worker 心跳 ----------
    def stats_for_projects(self, project_ids: list[int] | None) -> dict:
        """项目范围的作业事实（P2 生产统计的读数出口）。

        为什么另开一个方法而不是让界面去拼 `cost_summary`：`cost_summary` 的口径是
        **成本**（`BILLABLE_WHERE` 只收计得上价的那几条），拿它当"跑了多少条、
  成功几条"会悄悄漏掉本地作业——本地不计费。这里按状态×能力如实数，
        金额仍走与成本账共用的 billing_summary 查询。

        只读、同一快照内聚合，不 JOIN 产物表：这条接口挂在工作台上，每次打开都跑。
        """
        where, args = self._scope(project_ids)
        with read_snapshot() as conn:
            by_group = conn.execute(
                f"""SELECT status, capability,
                           COUNT(*) AS n,
                           SUM(COALESCE(elapsed_ms, 0)) AS total_ms,
                           SUM(CASE WHEN elapsed_ms IS NOT NULL THEN 1 ELSE 0 END) AS timed,
                           MAX(elapsed_ms) AS max_ms
                      FROM job WHERE {where}
                     GROUP BY status, capability""", args).fetchall()
            recovery = read_recovery(conn, where, args).summary()
            codes = conn.execute(
                f"""SELECT error_code, COUNT(*) AS n FROM job
                     WHERE {where} AND status IN ('failed', 'needs_attention')
                       AND error_code IS NOT NULL AND error_code <> ''
                     GROUP BY error_code
                     ORDER BY n DESC, error_code LIMIT 12""", args).fetchall()
            # 重试的两端各数一次：`retry_of_job_id` 非空＝这一条是重投出来的，
            # `superseded_by_job_id` 非空＝这一条被后来的顶掉了。job 表没有
            # `retry_count` 那一列（那是产线节点上的），别拿节点口径来数作业。
            retried = conn.execute(
                f"""SELECT SUM(CASE WHEN retry_of_job_id IS NOT NULL THEN 1 ELSE 0 END) AS n,
                           SUM(CASE WHEN superseded_by_job_id IS NOT NULL THEN 1 ELSE 0 END) AS m
                      FROM job WHERE {where}""", args).fetchone()
            # 每条能力各自的**采样**峰值。`child_peak_rss_sampled_kb` 是 worker
            # 里 `_RssWatch` 按秒采的这棵子进程树峰值；老的行没有这一栏，`json_extract`
            # 给 NULL，于是那一档显示「没读数」而不是拿 `child_max_rss_kb`（生命周期值）冒充。
            sample = _resource_number("child_peak_rss_sampled_kb")
            peaks = conn.execute(
                f"""SELECT capability,
                           MAX({sample}) AS peak_kb,
                           COUNT({sample}) AS n
                      FROM job
                     WHERE {where} AND status = 'succeeded'
                       AND execution_mode = 'local' AND json_valid(resources_json)
                     GROUP BY capability""", args).fetchall()
        return {"by_group": [dict(r) for r in by_group],
                "peaks": [dict(r) for r in peaks],
                "recovery": recovery,
                "by_error_code": [dict(r) for r in codes],
                "retried": int(retried["n"] or 0),
                "superseded": int(retried["m"] or 0)}
