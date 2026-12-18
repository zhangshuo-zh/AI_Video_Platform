"""冻结成片的视觉抽检计划。所有时间、镜序、对象与检查维度均由服务端决定。"""
from __future__ import annotations

from .timing import placements

LABELS = {"face": "角色外观", "outfit": "服装", "prop": "道具", "motion": "动作衔接"}
KINDS = {"shot": "镜内变化", "cut": "相邻切点", "return": "再次出镜"}


def subject_ids(group):
    return {kind: [t["id"] for t in group.get("targets", []) if t["kind"] == kind]
            for kind in ("character", "prop")}


def with_subjects(saved, group):
    """旧版四帧回执仅在冻结计划和采样位置一致时补齐对象范围。"""
    if "subject_ids" not in saved and all(saved[k] == group[k] for k in ("key", "kind", "shots", "times_ms")):
        return {**saved, "subject_ids": subject_ids(group)}
    return saved


def _assets(shot):
    return {a["id"]: a for a in shot.get("continuity_assets") or []
            if a.get("kind") in ("character", "prop")}


def _form(asset):
    return sorted(v["id"] for v in asset.get("variants") or [])


def plan(timeline: dict, metrics: dict) -> list[dict]:
    shots = timeline["shots"]
    spans = placements(shots)
    duration = metrics.get("video_duration_ms") or metrics["duration_ms"]
    pad = max(80, round(1500 / (metrics.get("fps") or 24)))
    assets = [_assets(shot) for shot in shots]
    windows = []
    for i, (s, span) in enumerate(zip(shots, spans, strict=True)):
        fade = min(350, round(span.duration_ms / 4)) if s.get("transition") == "fade_black" else 0
        start = span.start_ms + max(fade, span.overlap_ms) + pad
        stop = min(span.end_ms - fade, spans[i+1].start_ms if i+1 < len(shots) else duration, duration) - pad
        windows.append((start, stop))

    groups: list[dict] = []

    def add(i: int, j: int):
        left, right = windows[i], windows[j]
        # 极短镜头无法提供有区分度的四帧，不能把叠化或邻镜当作该镜证据。
        if min(left[1]-left[0], right[1]-right[0]) < 3 * pad:
            return
        kind = "shot" if i == j else "cut" if i+1 == j else "return"
        common = [a for k, a in assets[i].items() if k in assets[j] and a["kind"] == assets[j][k]["kind"]
                  and _form(a) == _form(assets[j][k])]
        actors = [a for a in common if a["kind"] == "character"][:6]
        objects = [a for a in common if a["kind"] == "prop"][:6]
        people = [str(a["name"])[:48] for a in actors]
        props = [str(a["name"])[:48] for a in objects]
        checks = (["face", "outfit"] if people else []) + (["prop"] if props else [])
        if kind != "return" and timeline.get("mode") != "animatic" and (i == j or people or props):
            checks.append("motion")
        if not checks:
            return
        if i == j:
            times = [round(left[0] + (left[1]-left[0])*n/3) for n in range(4)]
        elif kind == "cut":
            times = [max(left[0], left[1]-550), left[1], right[0], min(right[1], right[0]+550)]
        else:
            times = [round(sum(left)/2), left[1], right[0], round(sum(right)/2)]
        seqs = [shots[i]["seq"]] if i == j else [shots[i]["seq"], shots[j]["seq"]]
        groups.append(dict(key=f"{i+1}-{j+1}", kind=kind, shots=seqs, times_ms=times, checks=checks,
                           people=people, props=props, targets=actors + objects))

    last: dict[int, int] = {}
    for j, refs in enumerate(assets):
        # 同一对镜头多项资产复现只发一次，不拿同名的其他资产配对。
        for i in sorted({last[k] for k in refs if k in last}):
            add(i, j)
        last.update(dict.fromkeys(refs, j))
    for j in range(len(shots)):
        add(j, j)
    return sorted(groups, key=lambda g: ({"return": 0, "cut": 1, "shot": 2}[g["kind"]],
                                         not g["props"], not g["people"]))
