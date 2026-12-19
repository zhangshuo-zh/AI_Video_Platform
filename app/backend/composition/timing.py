"""无 I/O 的剪辑计算。所有时间单位均为毫秒，出点不含末帧。"""
from __future__ import annotations

from dataclasses import dataclass


def trim_window(start: int, end: int, raw_ms: int, *, strict: bool) -> tuple[int, int]:
    """出点 0 表示片尾。旧的普通粗剪允许超长出点，采用版必须落在所见素材内。"""
    if start < 0 or end < 0:
        raise ValueError("剪点不能小于 0")
    if start >= raw_ms:
        raise ValueError(f"入场点（{start}ms）超出视频时长（{raw_ms}ms）")
    if end and end <= start:
        raise ValueError("出场点必须大于入场点")
    if strict and end > raw_ms:
        raise ValueError(f"出场点超出视频时长（{raw_ms}ms），请调整剪点或使用完整片段")
    stop = min(end or raw_ms, raw_ms)
    if stop - start < 100:
        raise ValueError(f"裁剪后有效时长不足 100ms（{stop - start}ms）")
    return start, stop


def crossfade_overlap_ms(prev_dur_ms: int, cur_dur_ms: int, transition: str) -> int:
    """计算 crossfade 转场的叠化重叠时长；长度过短时退化为 0（硬切）以防滤镜报错。"""
    if transition != "crossfade":
        return 0
    overlap = min(300, max(0, prev_dur_ms) // 4, max(0, cur_dur_ms) // 4)
    return overlap if overlap >= 80 else 0


@dataclass(frozen=True, slots=True)
class Placement:
    start_ms: int
    duration_ms: int
    overlap_ms: int

    @property
    def end_ms(self) -> int:
        return self.start_ms + self.duration_ms


def placements(rows: list[dict]) -> list[Placement]:
    """叠化在后一个镜头的开头扣减一次。连续叠化按相邻两镜各自的有效时长计算。"""
    result: list[Placement] = []
    for row in rows:
        duration = int(row["duration_ms"])
        previous = result[-1] if result else None
        overlap = crossfade_overlap_ms(previous.duration_ms, duration, row.get("transition") or "cut") if previous else 0
        result.append(Placement(previous.end_ms - overlap if previous else 0, duration, overlap))
    return result


def layout(rows: list[dict]) -> tuple[dict[int, int], int]:
    spans = placements(rows)
    return ({int(row["shot_id"]): span.start_ms for row, span in zip(rows, spans, strict=True)},
            spans[-1].end_ms if spans else 0)


def original_clips(timeline: dict) -> list[dict]:
    """由已采用的视频重建原声，复剪时不沿用旧片源和旧剪点。无此字段的旧快照保持静音。"""
    mode = timeline.get("source_audio", "off")
    if mode == "off" or not any(s["video"].get("has_audio") for s in timeline["shots"]):
        return []
    spoken = {c.get("shot_id") for c in timeline["audio"] if c["kind"] == "dialogue"}
    rows = timeline["shots"]
    spans = placements(rows)
    result = []
    for i, (shot, span) in enumerate(zip(rows, spans, strict=True)):
        video = shot["video"]
        if not video.get("has_audio") or (mode == "auto" and shot["shot_id"] in spoken):
            continue
        result.append({
            "kind": "original", "clip_id": None, "shot_id": shot["shot_id"],
            "speaker": f"第 {shot['seq']} 镜原声", "source_root": video.get("source_root", "jobs"),
            "path": video["path"], "sha256": video["sha256"], "bytes": video["bytes"],
            "trim_in_ms": shot["trim_in_ms"], "start_ms": span.start_ms, "duration_ms": span.duration_ms,
            "fade_in_ms": span.overlap_ms, "fade_out_ms": spans[i + 1].overlap_ms if i + 1 < len(spans) else 0,
        })
    return result


def check_snapshot(timeline: dict) -> None:
    """从冻结的片长和剪点复算，不读已修改的工作版。拒绝不一致的入点和总时长。"""
    rows = timeline.get("shots")
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("冻结镜头列表为空或格式不正确")
    seen: set[int] = set()
    for shot in rows:
        label = f"第 {shot.get('seq')} 镜"
        sid = shot.get("shot_id")
        if type(sid) is not int or sid <= 0 or sid in seen:
            raise ValueError(f"{label}的镜头编号缺失或重复")
        seen.add(sid)
        start, end = shot.get("trim_in_ms", 0), shot.get("trim_out_ms", 0)
        raw, duration = shot.get("raw_duration_ms"), shot.get("duration_ms")
        if any(type(v) is not int for v in (start, end, raw, duration)):
            raise ValueError(f"{label}的时长或剪点不完整")
        if shot.get("transition", "cut") not in ("cut", "fade_black", "crossfade"):
            raise ValueError(f"{label}的转场无效")
        try:
            first, last = trim_window(start, end, raw, strict=True)
        except ValueError as exc:
            raise ValueError(f"{label}的{exc}") from exc
        if last - first != duration:
            raise ValueError(f"{label}的剪点与入片时长不一致")
    starts, total = layout(rows)
    for shot in rows:
        # 早期快照未存 start_ms，按同一公式复算。
        if "start_ms" in shot and (type(shot["start_ms"]) is not int or shot["start_ms"] != starts[shot["shot_id"]]):
            raise ValueError(f"第 {shot.get('seq')} 镜起点与剪辑时间线不一致")
    if type(timeline.get("total_duration_ms")) is not int or timeline["total_duration_ms"] != total:
        raise ValueError("成片总时长与剪辑时间线不一致")
