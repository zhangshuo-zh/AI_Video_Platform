"""production stats 业务域。"""
from __future__ import annotations

from log import get_logger as _get_logger

from pathlib import Path
from job_costs import currency_breakdown
from repositories.jobs import jobs as job_repo
from repositories.reviews import reviews
import diskplan
import error_catalog
import subprocess

_audit_log = _get_logger(__name__)



# ---------------------------------------------------------------- 单镜头工作台


def _machine_total_gb() -> float:
    """物理内存总量（GB）。macOS 读 `sysctl hw.memsize`，Linux 回落到 /proc/meminfo。
    读不到就返回 0，让界面写「问不到这台机器有多少内存」，而不是猜一个 16。"""
    global _MACHINE_TOTAL_GB
    if _MACHINE_TOTAL_GB is not None:
        return _MACHINE_TOTAL_GB
    total = 0.0
    try:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"],
                             capture_output=True, text=True, timeout=2).stdout.strip()
        if out.isdigit():
            total = int(out) / 1024 ** 3
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        _audit_log.debug("_machine_total_gb_fallback error=%s", type(exc).__name__)
        total = 0.0
    if not total:
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024 / 1024 ** 3
                    break
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            _audit_log.debug("_machine_total_gb_fallback error=%s", type(exc).__name__)
            total = 0.0
    _MACHINE_TOTAL_GB = round(total, 1)
    return _MACHINE_TOTAL_GB



_MACHINE_TOTAL_GB: float | None = None



def _memory_readout(peak_rows: list[dict]) -> dict:
    """每条能力各自的内存峰值，以及「再并行一条扛不扛得住」的参考值。

    参考值的算法写在字段里（`formula`），因为它是一个**可以复核的除法**，
    不是一句结论：`(物理内存 × 0.8) ÷ 该能力单条采样峰值` 取整。
    0.8 是给系统与缓存留的余量——与合成前检查里磁盘阈值同一个思路
    （给余量、把余量写出来，而不是算到刚好满）。没有读数时一律给 None，
    不写「1 条应该没问题」这种没有依据的安慰。
    """
    by_capability = {}
    for row in peak_rows:
        peak_kb = row.get("peak_kb")
        if not peak_kb:
            continue
        by_capability[row["capability"]] = {
            "peak_gb": round(int(peak_kb) / 1024 ** 2, 2),
            "sampled_jobs": int(row["n"] or 0)}
    total = _machine_total_gb()
    hints = {}
    for capability, item in by_capability.items():
        if total and item["peak_gb"]:
            hints[capability] = {
                "parallel_reference": max(1, int(total * 0.8 // item["peak_gb"])),
                "formula": "(" + str(total) + " × 0.8) ÷ "
                          + str(item["peak_gb"]) + " 取整"}
    return {"machine_total_gb": total, "by_capability": by_capability,
            "parallel_reference": hints,
            "note": "峰值＝worker 按秒采的**这一条作业**的子进程树；"
                    "可能低于真实峰值，但不会把上一条的峰值算到这一条头上"}



def _team_readout(project_id: int) -> dict:
    """协作读数：谁提交了多少、谁签了几次。两个限制必须跟着数字一起显示。

    一、作业条数不等于产量：一次批量重投会算成同一个人的多条，一次产线运行会一次
    多出 N 条；这里只把 `created_by` 如实数出来，不排"谁贡献大"。
    二、签得少不等于质量差：谁能审到哪一条由可见性与分工决定，平台没有操作审计
    （设计稿 §8 明写不做），所以这里也不合成通过率、不做排名。
    """
    submissions = {int(r["user_id"]) if r["user_id"] is not None else 0: r
                   for r in job_repo.submission_counts([project_id])}
    by_user: dict[int, dict] = {}
    for user_id, row in submissions.items():
        by_user[user_id] = {"user_id": user_id or None,
                            "name": row["name"] or f"账号 #{user_id}",
                            "submitted": int(row["n"]),
                            "succeeded": int(row["ok"] or 0),
                            "busy_ms": int(row["busy_ms"] or 0),
                            "signs": {}}
    for row in reviews.signer_counts([project_id]):
        user_id = int(row["user_id"]) if row["user_id"] is not None else 0
        entry = by_user.setdefault(user_id, {
            "user_id": user_id or None,
            "name": row["name"] or f"账号 #{user_id}",
            "submitted": 0, "succeeded": 0, "busy_ms": 0, "signs": {}})
        entry["signs"][row["decision"]] = entry["signs"].get(row["decision"], 0) + int(row["n"])
    members = sorted(by_user.values(),
                     key=lambda m: (-m["submitted"], -sum(m["signs"].values()), str(m["name"])))
    return {"members": members,
            "caveats": ["作业条数不等于产量：一次批量重投会算成同一个人的多条",
                        "不排通过率也不排名：谁能审到哪一条由可见性与分工决定，平台没有操作审计"]}



def project_stats(project_id: int, overview: dict | None = None) -> dict:
    """项目层的生产统计与质量读数（任务书 §15 的 P2「生产统计」「质量分析」里**能算的那半**）。

    三个读数出口，一个都不新造判据：
      * 作业事实＝`jobs.stats_for_projects`（状态×能力如实数）；
      * 金额＝`jobs.billing_summary`——它与成本账、项目看板共用同一条 `BILLABLE_WHERE`，
        在这里重抄一遍 WHERE 就是第二本账；
      * 签字结论＝`reviews.decision_counts`。

    排期按同项目、同执行环境与规格的成功整镜计时分组，至少两个有效样本才推算。
    能力状态统计保留失败和取消的耗时，两种口径独立。
    同样不做的是"推荐重做哪一镜"：那需要质量标准，库里只有人的点击结果。
    """
    stats = job_repo.stats_for_projects([int(project_id)])
    by_status: dict[str, int] = {}
    by_capability: dict[str, dict] = {}
    for row in stats["by_group"]:
        status, capability, n = row["status"], row["capability"], int(row["n"])
        by_status[status] = by_status.get(status, 0) + n
        cap = by_capability.setdefault(capability, {
            "total": 0, "succeeded": 0, "failed": 0, "needs_attention": 0,
            "other": 0, "total_ms": 0, "timed": 0, "max_ms": 0})
        cap["total"] += n
        if status == "succeeded":
            cap["succeeded"] += n
        elif status == "failed":
            cap["failed"] += n
        elif status == "needs_attention":
            cap["needs_attention"] += n
        else:
            cap["other"] += n
        cap["total_ms"] += int(row["total_ms"] or 0)
        cap["timed"] += int(row["timed"] or 0)
        cap["max_ms"] = max(cap["max_ms"], int(row["max_ms"] or 0))
    for cap in by_capability.values():
        # 平均只按**量得出耗时的那些条**算：把没跑完的也算进分母，
        # 得到的不是"平均要跑多久"，而是一条被排队中拉低的假数。
        cap["avg_ms"] = round(cap["total_ms"] / cap["timed"]) if cap["timed"] else 0

    cost = job_repo.billing_summary([int(project_id)])
    currencies = currency_breakdown(cost["rows"])
    # 仍使用同一快照和原币微单位。未定价不进入金额分组，单列笔数。
    def amounts_for(status):
        rows = (row for row in cost["rows"] if row["billable_status"] == status)
        return {c.currency: c.total_micros for c in currency_breakdown(rows)}

    amounts = {item.currency or "—": round(item.total_micros / 1_000_000, 4) for item in currencies}

    signs: dict[str, dict[str, int]] = {}
    for row in reviews.decision_counts([int(project_id)]):
        bucket = signs.setdefault(row["target_kind"], {})
        bucket[row["decision"]] = bucket.get(row["decision"], 0) + int(row["n"])

    recovery = stats["recovery"]
    for item in recovery["current_errors"]:
        code = item["error_code"]
        item["label"] = error_catalog.lookup(code)["label"] if code else "未记录错误码"

    remaining = 0
    if overview is not None:
        for ep in overview.get("per_episode", []):
            remaining += max(0, int(ep["shots"]) - int(ep["videos_succeeded"]))
    from services.production_pkg.forecast import schedule

    return {
        "jobs_total": sum(by_status.values()),
        "by_status": by_status,
        "by_capability": by_capability,
        "recovery": recovery,
        "top_error_codes": [
            {"error_code": row["error_code"], "n": int(row["n"]),
             # 原因分布直接借异常目录的中文名：界面不必再抄一份码表（§14 那一条纪律）
             "label": error_catalog.lookup(row["error_code"])["label"]}
            for row in stats["by_error_code"]],
        "retries": {"resubmitted": stats["retried"],
                    "superseded": stats["superseded"]},
        "memory": _memory_readout(stats["peaks"]),
        "disk": diskplan.disk_readout(project_id, shots_missing=remaining),
        "team": _team_readout(int(project_id)),
        "money": {"by_currency": amounts,
                  "unpriced_cloud": cost["unpriced"],
                  "by_currency_micros": {c.currency: c.total_micros for c in currencies},
                  "known_micros": amounts_for("known"),
                  "pending_micros": amounts_for("pending_reconciliation"),
                  "result_attention": cost["result_attention"],
                  "pending_cloud": cost["pending_cloud"],
                  "cost_scope": "与成本账同一条 BILLABLE_WHERE（只算计得上价的）"},
        "signs": signs,
        "estimate": schedule(project_id, remaining),
        "not_computed": ["哪个镜头该重做（需要质量标准，库里只有人的点击结果）",
                         "推荐换哪一档模型（配置不补位，见裁定 MC1）"],
    }
