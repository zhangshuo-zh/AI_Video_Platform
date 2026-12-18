"""外部逐条推理回执。只保存计时与标识，客户端合计和路径不入账。"""
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from job_media import is_splice
from repositories import production_cost as repo
from repositories.content import episodes, shots
from repositories.jobs import jobs

MICROSECOND = timedelta(microseconds=1)
MAX_ID = 2**63 - 1


class ShotMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    seq: int = Field(gt=0, le=MAX_ID)
    shot_id: int = Field(gt=0, le=MAX_ID)
    revision: int = Field(gt=0, le=MAX_ID)


class ReceiptImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(gt=0, le=MAX_ID)
    episode_seq: int = Field(gt=0)
    shots: list[ShotMatch] = Field(max_length=500)
    report: dict


class ReceiptLink(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(gt=0, le=MAX_ID)
    job_id: int | None = Field(gt=0, le=MAX_ID)


def _require(condition: object, reason: str = "请检查回执内容和镜号映射"):
    if not condition:
        raise HTTPException(422, reason)


def _micros(value: object, limit: int) -> int:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value <= limit:
        raise HTTPException(422, "回执时价或耗时超出范围")
    amount = int((Decimal(str(value)) * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
    _require(amount > 0)
    return amount


def _timestamp(value: str) -> datetime:
    _require(isinstance(value, str) and len(value) <= 48)
    dt = datetime.fromisoformat(value)
    _require(dt.tzinfo is not None, "时间戳须含时区")
    return dt


def _interval(item: dict) -> dict:
    try:
        elapsed = _micros(item["execution"]["seconds"], 30 * 86400)
        submitted, success, finished = map(_timestamp, (item["submitted"], item["execution_success"], item["finished"]))
        wait = (success - submitted) // MICROSECOND - elapsed
        transfer = (finished - success) // MICROSECOND
    except (TypeError, ValueError, KeyError, OverflowError):
        raise HTTPException(422, "每条回执需要有效的执行秒数、提交、执行成功和收回时间") from None
    # 回执的执行秒数可能已按毫秒四舍五入。
    _require(submitted < success and wait >= -1000 and transfer >= 0 and
             finished - submitted <= timedelta(days=31), "回执执行时长与提交和收回区间不符")
    return dict(execution_us=elapsed, wait_us=max(0, wait), transfer_us=transfer,
                submitted=submitted.isoformat(), finished=finished.isoformat())


def _entries(pid: int, eid: int, data: ReceiptImport, user_id: int) -> list[dict]:
    report = data.report
    episode = episodes.get(eid)
    if not episode or pid != data.project_id or episode["seq"] != data.episode_seq:
        raise HTTPException(409, "项目或集号已变，请刷新后重试")
    for key, value in (("project_id", pid), ("episode_id", eid), ("episode_seq", data.episode_seq)):
        _require(report.get(key, value) == value, "回执与当前项目或集不符")
    currency = report.get("currency")
    _require(isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency), "请使用三位大写币种代码")
    rate = _micros(report.get("hourly_rate"), 1_000_000)
    grouped, takes = report.get("shots"), report.get("takes")
    if not (isinstance(grouped, dict) and 0 < len(grouped) == len(data.shots)
            and isinstance(takes, dict) and 0 < len(takes) <= 500):
        raise HTTPException(422, "回执需逐镜对应，限 1 至 500 条任务")
    selected = {m.seq: m for m in data.shots}
    mirrors = {s["seq"]: s for s in shots.list_by_episode(eid)}
    ids: set[str] = set()
    results = []
    unseen = set(takes)
    for key, group in grouped.items():
        _require(re.fullmatch("[0-9]{1,10}", key) and isinstance(group, dict))
        seq = int(key)
        match = selected.pop(seq, None)
        shot = mirrors.get(seq)
        if not shot or not match or (match.shot_id, match.revision) != (shot["id"], shot["revision"]):
            raise HTTPException(409, f"镜 {seq} 缺失或已改动，请刷新后重新核对")
        _require(group.get("shot_id", shot["id"]) == shot["id"], "回执指定的镜头与当前镜号不符")
        names = group.get("takes")
        _require(isinstance(names, list) and 0 < len(names) <= len(takes))
        for index, take in enumerate(names):
            _require(isinstance(take, str) and re.fullmatch(r"[\w.-]{1,64}", take)
                     and take in unseen and isinstance(takes[take], dict), "回执任务名称重复、无效或遗漏")
            unseen.remove(take)
            item = takes[take]
            prompt_id = item.get("prompt_id")
            _require(isinstance(prompt_id, str) and re.fullmatch("[A-Za-z0-9._:-]{1,128}", prompt_id)
                     and prompt_id not in ids, "回执任务标识重复或无效")
            ids.add(prompt_id)
            results.append(dict(project_id=pid, episode_id=eid, shot_id=shot["id"], original_seq=seq,
                                prompt_id=prompt_id, take=take, is_retake=int(index > 0),
                                currency=currency, hourly_micros=rate, updated_by=user_id, **_interval(item)))
    _require(not unseen, "回执中有尚未映射到镜头的任务")
    if ids & repo.known_requests(pid):
        raise HTTPException(409, "已有平台作业记录了同一任务，请勿重复计入")
    return results


def register(pid: int, eid: int, data: ReceiptImport, user_id: int) -> dict:
    counts = {"added": 0, "reused": 0}
    for entry in _entries(pid, eid, data, user_id):
        result = repo.insert(entry)
        if result == "conflict":
            raise HTTPException(409, "同一外部任务已登记，镜头、顺序、时价或时间与原记录不符")
        counts[result] += 1
    return counts


def upload_params(job, raw) -> dict | None:
    """只有直接上传的素材和上传替换片段可关联，平台生成的片段已有自己的计量。"""
    splice = is_splice(job)
    if (not splice and job["provider_code"] != "local-import") or job["status"] != "succeeded" or job["capability"] != "video":
        return None
    try:
        params = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(params, dict):
        return None
    segment = params.get("segment")
    if segment and (not isinstance(segment, dict) or segment.get("replacement_job_id") is not None):
        return None
    return params


def connect(pid: int, eid: int, receipt_id: int, data: ReceiptLink, user_id: int) -> dict:
    receipt = repo.get_receipt(pid, eid, receipt_id)
    if not receipt:
        raise HTTPException(404, "找不到这条回执")
    if data.job_id is not None:
        job = jobs.get(data.job_id)
        shot = shots.get(receipt["shot_id"]) if receipt["shot_id"] else None
        if (not job or not shot or shot["episode_id"] != eid or job["project_id"] != pid
                or job["episode_id"] != eid or job["shot_id"] != shot["id"]
                or upload_params(job, job["params_json"]) is None):
            raise HTTPException(404, "找不到同镜成功导入的视频")
    if not repo.link(receipt_id, data.job_id, user_id, data.revision):
        raise HTTPException(409, "回执关联已更新，请刷新后重试")
    return {"revision": data.revision + 1, "job_id": data.job_id}
