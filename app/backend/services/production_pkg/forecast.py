"""排期、局部返工与提交时预估共用同规格的成功样本。只作参考，不参与扣费。"""
from __future__ import annotations

import json

from repositories.jobs import jobs
from .metering import execution_amount, rounded

MIN_SAMPLES = 2


def _known(row):
    return all(type(row[k]) is int and 0 < row[k] < 1_000_000 for k in ("width", "height", "frames"))


def estimate(row, hourly_micros=None, *, timing_only=False):
    known = _known(row)
    ms = int(row["avg_ms"]) if known and row["n"] >= MIN_SAMPLES else None
    group = {k: row[k] for k in ("mode", "provider", "model", "instance_id", "operation", "n")}
    group.update({k: row[k] if known else None for k in ("width", "height", "frames")})
    group["ms"] = ms
    if row.get("profile"):
        group["profile"] = row["profile"]
    if timing_only:
        return group
    cost, currency, basis = None, None, None
    if ms and row["operation"] != "splice":
        if row["mode"] == "local" and hourly_micros is not None and (
                not row["rate"] or row["engine_currency"] == "CNY"):
            cost, currency, basis = rounded(execution_amount(hourly_micros, ms * 1000)), "CNY", "manual"
        elif row["mode"] == "local" and row["rate"] and row["engine_currency"]:
            cost = rounded(execution_amount(row["rate"], ms * 1000))
            currency, basis = row["engine_currency"], "engine"
        elif row["mode"] == "cloud" and row["currency"]:
            for key in ("actual", "quoted"):
                if row[key] is not None:
                    cost, currency, basis = int(row[key]), row["currency"], key
                    break
    return dict(group, cost_micros=cost, currency=currency, basis=basis)


def schedule(pid: int, remaining: int) -> dict:
    rows = [r for r in jobs.video_samples(pid) if r["operation"] == "whole"]
    groups = [estimate(row, timing_only=True) for row in rows]
    for group in groups:
        group["minutes"] = round(remaining * group["ms"] / 60000, 2) if remaining and group["ms"] else None
    one = rows[0] if len(rows) == 1 else {}
    ms = groups[0]["ms"] if one else None
    cold, warm = one.get("cold") or 0, one.get("warm") or 0
    extra = max(0, round((one["cold_s"] - one["warm_s"]) * 1000)) if cold and warm else 0
    if not rows:
        reason = "本项目还没有已完成的视频作业可用于排期"
    elif len(rows) > 1:
        reason = "各个执行环境和规格分别估算，请按实际制作方案查看"
    elif not ms:
        reason = "缺少依据，需要完整画幅、帧数和至少两次同规格的成功生成"
    else:
        reason = f"同规格成功生成 {one['n']} 次，按单镜平均执行时间串行估算，未计排队和传输"
    return dict(remaining_shots=remaining, sample_jobs=sum(r["n"] for r in rows),
                avg_ms_per_shot=ms, minutes=groups[0]["minutes"] if one else None,
                cold_prompt_count=cold, warm_prompt_count=warm, cold_extra_ms=extra,
                minutes_if_all_new_prompts=round(remaining * (ms + extra * warm / one["n"]) / 60000, 2)
                if remaining and ms and extra and cold + warm == one["n"] else None,
                basis=reason, groups=groups, minimum=MIN_SAMPLES)


def options(pid, hourly_rate=None):
    """只暴露同项目已计时的规格与分组，不暴露提示词或未确认的供应商明细。"""
    rate = int(hourly_rate * 1_000_000) if hourly_rate is not None else None
    return {"groups": [estimate(r, rate) for r in jobs.video_samples(pid) if _known(r)],
            "minimum": MIN_SAMPLES}


def freeze(row: dict) -> str | None:
    params = row["params"]
    if row.get("provider_code") == "comfyui" and row.get("model_code") == "comfyui-video":
        from .video_budget import frozen_budget

        return frozen_budget(row)
    predicted = {}
    if _known({k: params.get(k) for k in ("width", "height", "frames")}):
        route = tuple(row[k] for k in ("execution_mode", "provider_code", "model_code", "engine_instance_id"))
        op = "segment" if row.get("segment_source_json") else "whole"
        for sample in jobs.video_samples(row["project_id"], route=route):
            if sample["operation"] == op and all(sample[k] == params[k] for k in ("width", "height", "frames")):
                predicted = estimate(sample)
                break
    if row["execution_mode"] == "cloud" and row.get("cost_micros") is not None:
        predicted.update(cost_micros=row["cost_micros"], currency=row["currency"], basis="confirmed")
    return json.dumps(predicted) if predicted else None


def reconcile(row, saved):
    """只有同币种、供应商已核实的实付金额才有金额偏差。"""
    if not isinstance(saved, dict) or not saved:
        return
    result = dict(saved)
    if saved.get("ms") and row["execution_us"] and row["outcome"] != "active":
        result["delta_us"] = row["execution_us"] - saved["ms"] * 1000
    if (row["basis"] == "actual" and saved.get("cost_micros") is not None
            and row["currency"] == saved.get("currency") and row["amount"] is not None):
        result["delta_micros"] = rounded(row["amount"]) - saved["cost_micros"]
    row["forecast"] = result
