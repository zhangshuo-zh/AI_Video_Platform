"""产线预演。跨镜依赖只改变派发时机，不能替换模板里的审核或媒体来源。"""
from __future__ import annotations

import hashlib
import json
from statistics import median

from repositories.jobs import jobs

from .constants import JOB_NODES, NODE_TYPE_LABELS, REVIEW_NODES, PipelineInvalid
from .templates import _find_cycle

_FFMPEG = {"lip_sync": "ffmpeg-lipsync-1", "export_compose": "ffmpeg-compose-1"}


def shot_problems(row) -> list[str]:
    problems = []
    if not (row["prompt"] or "").strip():
        problems.append("没有提示词")
    if not row["duration"] or float(row["duration"]) <= 0:
        problems.append("的时长不成立")
    return problems


def shot_scope(definition: dict, rows: list, plan: dict) -> list:
    ids = {r["id"] for r in rows}
    chosen = plan.get("shot_ids")
    if chosen is not None:
        if not chosen or len(chosen) != len(set(chosen)) or not ids.issuperset(chosen):
            raise PipelineInvalid("请选择本集镜头，不能留空、重复或引用其他集")
        if len(chosen) != len(ids) and not allow_subset(definition):
            raise PipelineInvalid("整集合成或汇总模板必须包含本集全部镜头")
        ids = set(chosen)
    deps = plan.get("shot_dependencies") or {}
    if deps:
        if not any(n.get("fan_out") == "shot" for n in definition["nodes"]):
            raise PipelineInvalid("该模板没有逐镜节点")
        if sum(map(len, deps.values())) > 2000:
            raise PipelineInvalid("跨镜依赖超过 2000 条，请减少重复等待")
        keys = {str(i) for i in ids}
        for target, sources in deps.items():
            if target not in keys or not sources or not ids.issuperset(sources):
                raise PipelineInvalid("前置镜头与目标镜头都必须在本次选择中")
            if int(target) in sources or len(sources) != len(set(sources)):
                raise PipelineInvalid("镜头不能等待自己或重复指定前置镜头")
        if _find_cycle([{"key": k, "depends_on": list(map(str, deps.get(k, [])))} for k in keys]):
            raise PipelineInvalid("镜头之间存在循环等待，请解除其中一条依赖")
    return [r for r in rows if r["id"] in ids]


def allow_subset(definition: dict) -> bool:
    nodes = definition["nodes"]
    fan = {n["key"] for n in nodes if n.get("fan_out") == "shot"}
    return bool(fan) and not any(n["key"] not in fan and (
        n["type"].startswith("export_") or fan.intersection(n.get("depends_on") or []))
        for n in nodes)


def add_waits(specs: list[dict], nodes: list[dict], waits: dict) -> None:
    if not waits:
        return
    fan = {n["key"] for n in specs if n.get("fan_out") == "shot"}
    roots = {n["key"] for n in specs if n["key"] in fan
             and not fan.intersection(n.get("depends_on") or [])}
    parents = {d for n in specs if n["key"] in fan for d in n.get("depends_on") or []}
    leaves = sorted(fan - parents)
    for n in nodes:
        sid = n["input"].get("shot_id")
        if sid and n["node_key"].rsplit("#s", 1)[0] in roots:
            n["depends_on"].extend(f"{key}#s{source}" for source in waits.get(str(sid), [])
                                   for key in leaves)
    # 多次先汇聚再分支的旧模板，跨镜追加依赖可能在展开后才成环。
    if _find_cycle([{"key": n["node_key"], "depends_on": n["depends_on"]} for n in nodes]):
        raise PipelineInvalid("展开后的节点存在循环等待，请改用并行模式")


def estimate(project_id: int, definition: dict, count: int, routes: dict, plan: dict) -> dict:
    """单次成功路径的累计作业机时。时租模拟与实际账单分离。"""
    items: list[dict] = []
    total = reviews = 0
    overrides = plan.get("seconds_per_job") or {}
    hourly = plan.get("hourly_fen")
    for n in definition["nodes"]:
        kind, key = n["type"], str(n["key"])
        qty = count if n.get("fan_out") == "shot" else 1
        total += qty
        if kind in REVIEW_NODES:
            reviews += qty
        if kind not in JOB_NODES:
            continue
        capability = JOB_NODES[kind]
        provider, model = (("ffmpeg", _FFMPEG[kind]) if kind in _FFMPEG
                           else routes.get(capability, ("", "")))
        samples = jobs.pipeline_timings(project_id, capability, provider, model) if model else []
        typical = round(median(samples)) if len(samples) >= 3 else None
        unit = overrides[key] * 1000 if key in overrides else typical
        items.append({"key": key, "type": kind, "label": n.get("label") or NODE_TYPE_LABELS[kind],
                      "count": qty, "provider": provider, "model": model,
                      "samples": len(samples), "median_ms": typical, "unit_ms": unit,
                      "estimated_ms": unit * qty if unit else None})
    if set(overrides).difference(i["key"] for i in items):
        raise PipelineInvalid("自填耗时只能用于当前模板的作业节点")
    known = sum(i["estimated_ms"] or 0 for i in items)
    missing = sum(i["count"] for i in items if not i["estimated_ms"])
    return {"items": items, "total": total, "reviews": reviews,
            "jobs": sum(i["count"] for i in items), "unknown": missing,
            "known_ms": known, "hourly_fen": hourly,
            "known_cny_micros": (known * hourly + 180) // 360 if hourly and known else None}


def preview_digest(template, snapshot: dict, definition: dict) -> str:
    data = [template["id"], template["version"], definition, snapshot]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
