"""视频提交前资源评估。只用本项目回执，建议不改变本次提交。"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json

from pydantic import ValidationError

import engines
from config import FRONTEND_DIR
from repositories.engine_instances import engine_instances
from repositories.jobs import jobs
from schemas.production import VideoBudgetIn
from shot_generation import measurements, unpack
from .forecast import MIN_SAMPLES
from .metering import execution_amount, rounded

GIB = 1024**3
LTX = "ltx-av"
WAN = "wan-i2v"
DUAL = "wan-flf"
NAMES = {WAN: "Wan 2.2 首帧", DUAL: "Wan 2.2 首尾帧", LTX: "LTX-2.5 音画"}


@dataclass(frozen=True)
class Spec:
    workflow: str
    width: int
    height: int
    frames: int
    fps: int
    steps: int


@dataclass(frozen=True)
class Sample:
    spec: Spec
    instance: int | None
    gpu: str
    ms: int | None
    peak: int | None
    capacity: int | None


@lru_cache(maxsize=1)
def _template():
    return json.loads((FRONTEND_DIR / "workflows" / "ltx-av.json").read_text(encoding="utf-8"))


def _spec(p: VideoBudgetIn) -> Spec | None:
    if not p.workflow_json.strip():
        if p.width % 16 or p.height % 16 or p.frames < 5 or (p.frames - 1) % 4:
            return None
        return Spec(DUAL if p.last_frame else WAN, p.width, p.height, p.frames, p.fps, p.steps)
    # 该模板固定两倍放大，普通表单的宽高不会改变实际出图。只允许基础尺寸不同。
    try:
        graph = json.loads(p.workflow_json)
        inputs = graph["6"]["inputs"]
        w, h = inputs["width"], inputs["height"]
        if not all(type(x) is int and 128 <= x <= 2048 and x % 32 == 0 for x in (w, h)):
            return None
        inputs.update(width=768, height=448)
        if graph != _template() or p.last_frame or p.frames < 9 or (p.frames - 1) % 8:
            return None
        return Spec(LTX, w * 2, h * 2, p.frames, p.fps, 0)
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        return None


def _request(params, instance_id, segment):
    fields = {k: params[k] for k in ("width", "height", "frames", "fps", "steps", "workflow_json")
              if params.get(k) is not None}
    return VideoBudgetIn(instance_id=instance_id, segment=segment,
                         last_frame=bool(str(params.get("last_frame_image") or "").strip()), **fields)


def _history(pid, segment):
    seen = set()
    for row in jobs.video_measurements(pid):
        if bool(row["segment"]) != segment:
            continue
        key = row["provider_request_id"] or row["id"]
        if key in seen:
            continue
        raw = unpack(row["resources_json"])
        m = measurements(raw)
        ms = m["execution_ms"]
        if not ms or ms > 604800000:
            ms = None
        gpu = m["gpu"] or {}
        if not ms and not gpu:
            continue
        params = unpack(row["params_json"])
        if not params:
            continue
        try:
            spec = _spec(_request(params, row["engine_instance_id"], segment))
        except ValidationError:
            continue
        if not spec:
            continue
        meta = unpack(unpack(raw.get("provider")).get("response_meta"))
        if any(meta.get(k) is not None and meta[k] != getattr(spec, k) for k in ("width", "height", "frames", "fps")):
            continue
        seen.add(key)
        yield Sample(spec, row["engine_instance_id"], m["gpu_name"].strip().casefold(), ms,
                     gpu.get("peak_bytes") or None, gpu.get("total_bytes"))


def _on_node(sample, node):
    gpu = node["gpu_name"].strip().casefold()
    return sample.instance == node["id"] and not (gpu and sample.gpu and sample.gpu != gpu)


def _capacity(node, history):
    """容量来自最近探测、登记或同设备回执。历史总占用不能直接与当前空闲量比较。"""
    cached = engines.peek("comfyui", node["endpoint"])
    if cached and cached[1] <= engines.PROBE_TTL_SECONDS:
        if cached[0].state == "missing":
            return None, "offline"
        live = cached[0].values.get("vram_total")
        if type(live) is int and live > 0:
            return live, "probe"
    old = next((s.capacity for s in history if s.capacity and _on_node(s, node)), None)
    registered = node["vram_gb"] * GIB if node["vram_gb"] else None
    if registered and (not old or registered <= old):
        return registered, "registered"
    return (old, "history") if old else (None, "unknown")


def _risk(peak, capacity):
    if not peak or not capacity:
        return "unknown"
    if peak > capacity:
        return "over"
    if capacity - peak < max(GIB, capacity // 10):
        return "tight"
    return "room"


def _reduce(spec):
    unit = 64 if spec.workflow == LTX else 16
    scale = 0.5 if spec.workflow == LTX else 0.75
    w, h = (int(round(n * scale / unit)) * unit for n in (spec.width, spec.height))
    if min(w, h) >= 256 and abs(w / h / (spec.width / spec.height) - 1) <= .05:
        return w, h
    return None


def _alternatives(spec, node, nodes, history, peak, capacity, segment):
    suggestions = []
    if not segment:
        # 先推荐已经跑过、有余量的同工作流小规格。未跑过的尺寸须标注试拍。
        sizes: dict[tuple, int] = {}
        for sample in history:
            other = sample.spec
            if (sample.peak and _on_node(sample, node) and other.workflow == spec.workflow
                    and (other.frames, other.steps, other.fps) == (spec.frames, spec.steps, spec.fps)
                    and other.width < spec.width and other.height < spec.height
                    and abs(other.width / other.height / (spec.width / spec.height) - 1) <= .05):
                size = (other.width, other.height)
                sizes[size] = max(sizes.get(size, 0), sample.peak)
        best = max((s for s, p in sizes.items() if _risk(p, capacity) == "room"), default=None)
        size = best or _reduce(spec)
        if size and (best or size not in sizes):
            suggestions.append(dict(kind="resize", width=size[0], height=size[1], tested=bool(best)))
        if spec.workflow == LTX:
            # 切到无声的单首帧路线，保持帧数和帧率，避免偷偷吞掉尾帧。
            suggestions.append(dict(kind="wan", width=min(832, spec.width),
                                    height=min(480, spec.height)))
    for candidate in nodes:
        if candidate["id"] == node["id"]:
            continue
        cap, source = _capacity(candidate, history)
        if _risk(peak, cap) != "room":
            continue
        prior = [s for s in history if s.spec == spec and _on_node(s, candidate) and s.peak]
        if prior and _risk(max(s.peak for s in prior), cap) != "room":
            continue
        suggestions.append(dict(kind="node", instance_id=candidate["id"], capacity_bytes=cap,
                                tested=bool(prior), capacity_source=source))
    return suggestions


def evaluate(pid: int, p: VideoBudgetIn) -> dict:
    spec = _spec(p)
    nodes = [n for n in engine_instances.instances() if n["enabled"] and n["engine_code"] == "comfyui"]
    node = next((n for n in nodes if not p.instance_id or n["id"] == p.instance_id), None)
    if not node or not spec:
        return dict(risk="unknown", reason="no_node" if not node else "unsupported", suggestions=[])
    history = list(_history(pid, p.segment))
    capacity, source = _capacity(node, history)
    exact = [s for s in history if s.spec == spec]
    local = [s for s in exact if _on_node(s, node)]
    times = [s.ms for s in local if s.ms]
    peaks = [s.peak for s in local if s.peak]
    origin = "local" if peaks else "other"
    if not peaks:
        peaks = [s.peak for s in exact if s.peak]
    peak = max(peaks, default=None)
    risk = _risk(peak, capacity)
    mean = rounded(sum(times) / len(times)) if times else None
    rate = node["hourly_price_micros"]
    cost = rounded(execution_amount(rate, mean * 1000)) if mean and rate else None
    stable = len(times) >= MIN_SAMPLES
    result = dict(workflow=spec.workflow, title=NAMES[spec.workflow], width=spec.width, height=spec.height,
                  frames=spec.frames, fps=spec.fps, steps=spec.steps, instance_id=node["id"],
                  operation="segment" if p.segment else "whole", n=len(times), vram_n=len(peaks),
                  ms=mean if stable else None, cost_micros=cost if stable else None,
                  reference_ms=mean if not stable else None, reference_cost_micros=cost if not stable else None,
                  currency=node["currency"], hourly_micros=rate, basis="engine" if cost is not None else None,
                  capacity_bytes=capacity, capacity_source=source, peak_bytes=peak,
                  peak_source=origin if peak else None, risk=risk, suggestions=[])
    if risk in ("over", "tight"):
        result["suggestions"] = _alternatives(spec, node, nodes, history, peak, capacity, p.segment)
    return result


def frozen_budget(row):
    try:
        request = _request(row["params"], row.get("engine_instance_id"), bool(row.get("segment_source_json")))
    except ValidationError:
        return None
    result = evaluate(row["project_id"], request)
    result.pop("suggestions")
    return json.dumps(result, ensure_ascii=False) if result.get("workflow") else None
