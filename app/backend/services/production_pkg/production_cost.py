"""分集累计计量。选中的成功合成只决定素材归属和摊销分母。"""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import json
import re

from fastapi import HTTPException

from job_billing import job_counts
from shot_generation import measurements
from repositories import production_cost as repo
from .production_receipts import upload_params
from .forecast import reconcile
from .metering import execution_amount, rounded as _round

ENDED = {"succeeded", "failed", "cancelled", "needs_attention"}


def _json(value, kind=dict):
    try:
        parsed = json.loads(value)
        if isinstance(parsed, kind):
            return parsed
    except (ValueError, TypeError, RecursionError):
        pass
    return kind()


def _positive(value):
    return value if type(value) is int and value > 0 else None


def _between(start, end) -> int | None:
    try:
        us = (datetime.fromisoformat(end) - datetime.fromisoformat(start)) // timedelta(microseconds=1)
        return us if us >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _visible_video(part, jobs, used):
    """沿同镜原片向前追溯。后一次替换覆盖的帧、出入点之外的帧不再贡献画面。"""
    jid = _positive(part["video"].get("job_id"))
    sid = _positive(part.get("shot_id"))
    seen = set()
    visible = None
    while sid and jid in jobs and jid not in seen and jobs[jid]["shot_id"] == sid:
        seen.add(jid)
        job = jobs[jid]
        segment = job["segment"]
        if not segment:
            used.add(jid)
            break
        params = job["media"]
        num, den, frames = (_positive(params.get(k)) for k in ("fps_num", "fps_den", "frame_count"))
        if visible is None and num and den and frames:
            tick = den * 1000
            lo = (_positive(part.get("trim_in_ms")) or 0) * num // tick
            end_ms = _positive(part.get("trim_out_ms"))
            hi = min(frames, (end_ms * num + tick - 1) // tick) if end_ms else frames
            visible = [(lo, hi)]
        start, end = segment.get("start_frame"), _positive(segment.get("end_frame"))
        contributes = True
        if visible is not None and type(start) is int and end and 0 <= start < end:
            contributes = any(start < hi and end > lo for lo, hi in visible)
            visible = [(a, b) for lo, hi in visible for a, b in ((lo, min(hi, start)), (max(lo, end), hi))
                       if a < b]
        if contributes:
            used.add(jid)
            clip = _positive(segment.get("replacement_job_id"))
            if clip in jobs and jobs[clip]["segment_shot"] == sid and jobs[clip]["capability"] == "video":
                used.add(clip)
        if visible == [] or segment.get("retained_frames") == 0:
            break
        jid = _positive(segment.get("source_job_id"))


def _contributors(data, pid, eid):
    """从成片快照回溯本集作业。局部替换按同镜父子关系去重，忽略循环或跨镜链接。"""
    choice = data["chosen"]
    timeline = _json(data.pop("timeline"))
    if not choice:
        return None, None, None
    measured = _positive(choice["duration_ms"])
    duration = measured or _positive(timeline.get("total_duration_ms"))
    source = "measured" if measured else "timeline" if duration else None
    episode = timeline.get("episode", {})
    parts = timeline.get("shots")
    if (timeline.get("project_id", pid) != pid or not isinstance(episode, dict) or episode.get("id", eid) != eid
            or not isinstance(parts, list) or not parts):
        return None, measured, "measured" if measured else None
    jobs = {j["id"]: j for j in data["jobs"] if j["status"] == "succeeded"}
    used = {choice["job_id"]}
    for part in parts:
        video = part.get("video") if isinstance(part, dict) else None
        if not isinstance(video, dict):
            return None, duration, source
        _visible_video(part, jobs, used)
    tracks = timeline.get("audio")
    if isinstance(tracks, list):
        paths = {a["path"] for a in tracks if isinstance(a, dict) and a.get("source_root", "jobs") == "jobs"
                 and isinstance(a.get("path"), str)}
        for j in jobs.values():
            if j["capability"] in {"tts", "music"} and any(
                isinstance(p, str) and p in paths for p in _json(j["result_paths_json"], list)
            ):
                used.add(j["id"])
    return used, duration, source


def _outcome(status, jid, used):
    if status != "succeeded":
        return status if status in ENDED else "active"
    if used is None or not jid:
        return "unknown"
    return "used" if jid in used else "unused"


def _charge(row, basis, currency=None, amount=None, rate=None):
    if rate is not None:
        row["hourly_micros"] = rate
        if row["execution_us"]:
            amount = execution_amount(rate, row["execution_us"])
    if amount is not None and isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency):
        row.update(currency=currency, amount=Decimal(amount), basis=basis)
    else:
        row.update(currency=None, amount=None, basis="excluded" if basis == "excluded" else "missing")
    return row


def _platform(job, used, shot_by_id, rate):
    sid = job["shot_id"] or job["segment_shot"]
    shot = shot_by_id.get(sid)
    provider = job["provider_code"]
    process = provider in ("local-import", "ffmpeg")
    segment = job["segment"]
    kind = "splice" if segment else "import" if provider == "local-import" else (
        "compose" if provider == "ffmpeg" else "segment" if job["segment_shot"] else "job")
    elapsed = (_positive(segment.get("processing_ms")) or _positive(job["elapsed_ms"])
               or _positive(job["wall_ms"]))
    execution = elapsed * 1000 if elapsed else _positive(_between(job["started_at"], job["finished_at"]))
    meter = measurements(job.get("resources_json")) if provider == "comfyui" else {}
    frozen = meter.get("frozen")
    if frozen:
        # 新视频缺少引擎事件时宁可留空；整单时间可能包含长时间排队和断线。
        measured = _positive(meter["execution_ms"])
        execution = measured * 1000 if measured else None
    status = job["status"]
    row = dict(source=kind, job_id=job["id"], capability=job["capability"], provider=provider,
               model=job["model_code"], shot_id=sid if shot else None, seq=shot["seq"] if shot else None,
               retake=bool(job["rework_of_job_id"] or job["retry_of_job_id"] or job["segment_shot"]),
               outcome=_outcome(status, job["id"], used), execution_us=execution, transfer_us=None,
               wait_us=_between(job["queued_at"], job["started_at"]))
    if frozen:
        transfer = meter["transfer_ms"]
        row.update(workflow=meter["workflow"], gpu=meter["gpu"], elapsed_ms=elapsed,
                   transfer_us=transfer * 1000 if transfer is not None else None,
                   engine_measured=bool(execution), frozen_hourly_micros=meter["hourly_micros"],
                   frozen_currency=meter["currency"])
    actual = job["actual_cost_micros"]
    if actual is not None:
        return _charge(row, "actual", job["currency"], actual)
    if process or status not in ENDED or (
        status == "cancelled" and not (job["started_at"] or execution or job["provider_request_id"])
    ):
        return _charge(row, "excluded")
    if job["billable_status"] in ("known", "pending_reconciliation"):
        basis = "known" if job["billable_status"] == "known" else "pending"
        return _charge(row, basis, job["currency"], job["cost_micros"])
    if job["execution_mode"] != "local":
        return _charge(row, "missing")
    hourly = meter["hourly_micros"] if frozen else job["engine_rate"]
    currency = meter["currency"] if frozen else job["engine_currency"]
    if rate is not None and (not hourly or currency == "CNY"):
        return _charge(row, "manual", "CNY", rate=rate)
    return _charge(row, "snapshot" if frozen else "engine", currency, rate=_positive(hourly))


def _external(receipt, used, shot_by_id, imports, rate):
    sid, jid = receipt["shot_id"], receipt["job_id"]
    if jid not in imports or imports[jid]["shot_id"] != sid:
        jid = None
    currency = receipt["currency"]
    manual = rate is not None and currency == "CNY"
    row = dict(source="external", receipt_id=receipt["id"], revision=receipt["revision"],
               take=receipt["take"], unused=bool(receipt["unused"]), job_id=jid,
               seq=shot_by_id.get(sid, {}).get("seq", receipt["original_seq"]),
               shot_id=sid, retake=bool(receipt["is_retake"]), submitted=receipt["submitted"],
               finished=receipt["finished"], execution_us=receipt["execution_us"], wait_us=receipt["wait_us"],
               transfer_us=receipt["transfer_us"], original_rate_micros=receipt["hourly_micros"],
               outcome="unused" if receipt["unused"] else _outcome("succeeded", jid, used))
    return _charge(row, "manual" if manual else "receipt", currency,
                   rate=rate if manual else receipt["hourly_micros"])


def _platform_rows(jobs, used, shots, rate):
    """供应商同一请求因回执重取而出现多行时，只计入最可信的一笔。"""
    ranks = {"actual": 5, "known": 4, "pending": 3, "manual": 2, "snapshot": 2, "engine": 2, "missing": 1, "excluded": 0}
    requests: dict[tuple, dict] = {}
    rows = []
    for job in jobs:
        row = _platform(job, used, shots, rate)
        reconcile(row, _json(job["forecast_json"]))
        rows.append(row)
        if not job["provider_request_id"]:
            continue
        key = job["provider_code"], job["provider_request_id"]
        other = requests.get(key)
        if other is None:
            requests[key] = row
            continue
        def priority(item):
            return (ranks[item["basis"]], bool(item.get("engine_measured")), item["outcome"] == "used")

        if priority(row) > priority(other):
            requests[key], duplicate = row, other
        else:
            duplicate = row
        duplicate.update(amount=None, basis="duplicate", currency=None)
        duplicate.pop("forecast", None)
    return rows


def shot_meters(jobs):
    """工作台复用分集账本的计时、金额与去重规则，仅返回当前窗口的作业。"""
    from repositories.engine_instances import engine_instances

    if not jobs:
        return {}
    instances = {i["id"]: i for i in engine_instances.instances()} if any(j["engine_instance_id"] for j in jobs) else {}
    prepared = []
    for job in jobs:
        instance = instances.get(job["engine_instance_id"])
        prepared.append(dict(job, segment_shot=None, segment={}, wall_ms=None,
                             engine_rate=instance["hourly_price_micros"] if instance else None,
                             engine_currency=instance["currency"] if instance else None))
    rows = _platform_rows(prepared, None, {}, None)
    _summary(rows, None)
    fields = ("workflow", "execution_us", "wait_us", "transfer_us", "gpu", "basis", "hourly_micros",
              "currency", "cost_micros", "engine_measured", "frozen_hourly_micros", "frozen_currency")
    return {row["job_id"]: {key: row[key] for key in fields if key in row} for row in rows}


def _summary(rows, duration):
    buckets: dict[str, Counter] = {}
    generation = []
    for row in rows:
        amount = row.pop("amount")
        row["cost_micros"] = _round(amount) if amount is not None else None
        if row["source"] in ("job", "segment", "external") and row["basis"] != "duplicate":
            generation.append(row)
        if amount is None:
            continue
        sums = buckets.setdefault(row["currency"], Counter())
        sums["total"] += amount
        sums[row["basis"]] += amount
        sums[row["outcome"]] += amount
        if row["retake"]:
            sums["retake"] += amount
    currencies = []
    for currency, sums in sorted(buckets.items()):
        currencies.append(dict(currency=currency, micros={k: _round(v) for k, v in sums.items()},
                               per_second_micros=_round(sums["total"] * 1000 / duration) if duration else None,
                               per_minute_micros=_round(sums["total"] * 60_000 / duration) if duration else None))
    times = {}
    for key in ("execution_us", "transfer_us", "wait_us"):
        samples = [r[key] for r in generation if r[key] is not None]
        times[key] = dict(sum=sum(samples) if samples else None, samples=len(samples))
    return dict(currencies=currencies, times=times, count=len(generation),
                outcomes=Counter(r["outcome"] for r in generation),
                missing=sum(r["basis"] == "missing" for r in rows),
                retakes=sum(r["retake"] for r in generation))


def _shot_totals(rows, shots):
    """按镜汇总视频与视频片段，金额在合计之后舍入，设备峰值取最大值。"""
    groups: dict[int, list] = {}
    for row in rows:
        if (row["shot_id"] and row["basis"] not in ("duplicate", "excluded")
                and (row["source"] == "external" or row.get("capability") == "video")):
            groups.setdefault(row["shot_id"], []).append(row)
    totals = []
    for sid, shot in shots.items():
        group = groups.get(sid)
        if not group:
            continue
        costs: Counter = Counter()
        for row in group:
            if row["amount"] is not None:
                costs[row["currency"]] += row["amount"]
        times = [r["execution_us"] for r in group if r["execution_us"] is not None]
        totals.append(dict(shot_id=sid, seq=shot["seq"], count=len(group),
                           execution_us=sum(times) if times else None, timed=len(times),
                           peak_bytes=max((r["gpu"]["peak_bytes"] for r in group if r.get("gpu")), default=None),
                           costs={k: _round(v) for k, v in costs.items()},
                           missing=sum(r["amount"] is None for r in group)))
    return totals


def calculate(pid: int, eid: int, composition_id: int | None, hourly_rate: Decimal | None) -> dict:
    data = repo.snapshot(pid, eid, composition_id)
    if not data or (composition_id is not None and not data["chosen"]):
        raise HTTPException(404, "找不到本集或已成功合成的版本")
    for job in data["jobs"]:
        media = job["media"] = _json(job["import_params"])
        segment = media.get("segment")
        job["segment"] = segment if isinstance(segment, dict) else {}
    used, duration, source = _contributors(data, pid, eid)
    jobs, receipts = data.pop("jobs"), data.pop("receipts")
    shot_by_id = {s["shot_id"]: s for s in data["shots"]}
    platform_ids = data.pop("requests")
    imports = {j["id"]: dict(job_id=j["id"], shot_id=j["shot_id"], filename=j["media"].get("filename"),
                             selected=j["id"] in used if used is not None else None)
               for j in jobs if j["shot_id"] in shot_by_id and upload_params(j, j["import_params"]) is not None}
    rate = int(hourly_rate * 1_000_000) if hourly_rate is not None else None
    rows = [_external(r, used, shot_by_id, imports, rate) for r in receipts if r["prompt_id"] not in platform_ids]
    duplicates = len(receipts) - len(rows)
    linked = {r["job_id"] for r in rows}
    unpriced_imports = sum(1 for key, item in imports.items() if item["selected"] and key not in linked)
    rows.extend(_platform_rows(jobs, used, shot_by_id, rate))
    duplicates += sum(r["basis"] == "duplicate" for r in rows)
    return dict(data, project_id=pid, episode_id=eid, duration_ms=duration, duration_source=source,
                adoption_known=used is not None, imports=list(imports.values()), duplicates=duplicates,
                unpriced_imports=unpriced_imports, shot_totals=_shot_totals(rows, shot_by_id),
                summary={**_summary(rows, duration), "job_counts": job_counts(jobs)}, rows=rows)
