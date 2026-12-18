"""把逐组抽检结果合并到已有技术报告。同组重跑替换，技术复检不能悄悄消掉视觉疑点。"""
from __future__ import annotations

from . import visual_feedback as feedback, visual_fusion as fusion
from .quality_rules import LIMIT
from .visual_plan import LABELS


def combine(report: dict, visual: dict, result: dict | None = None) -> dict:
    groups = {g["key"]: g for g in visual["groups"]}
    regions = {(g["key"], g["region"]["asset_id"]): g for g in visual.get("regions", [])}
    if result and "region" in result:
        slot = (result["key"], result["region"]["asset_id"])
        regions[slot] = fusion.retain(regions.get(slot), result)
    elif result:
        old = groups.get(result["key"])
        if old and all(old[k] == result[k] for k in ("model_key", "times_ms", "shots")):
            other = old if bool(old.get("references")) != bool(result.get("references")) else old.get("comparison")
            if other:
                # 只保留同一权重、同一采样组、另一种模式最近一次结果，禁止递归和重复计数。
                result = {**result, "comparison": {k: v for k, v in other.items() if k != "comparison"}}
        groups[result["key"]] = result
    tech = [x for x in report["findings"] if x["section"] != "visual"]
    warnings = report["warnings"] - (report.get("visual") or {}).get("risks", 0)
    findings = []
    # 同一组同一维度只提示一次。局部结果不能替整帧消警，局部独有疑点仍可定位。
    unclear = set()
    flagged = set()
    decisions = [fusion.fuse(g, groups.get(g["key"])) for g in regions.values()]

    current = {"groups": list(groups.values()), "total": visual["total"]}
    if regions:
        current.update(regions=list(regions.values()), fusion=decisions)
    notes = feedback.retained(current, visual.get("feedback"))
    if notes:
        current["feedback"] = list(notes.values())

    def evidence():
        for group in groups.values():
            for code, item in group["items"].items():
                yield group, code, item, None
        for summary in decisions:
            local = regions[summary["key"], summary["asset_id"]]
            samples = fusion.views(local)
            for code, decision in summary["items"].items():
                view = decision["source"]
                note = notes.get((summary["key"], summary["asset_id"], code))
                if note and note["verdict"] == "issue" and decision["state"] != "risk":
                    choice = view if view != "four" else fusion.view_of(local)
                    sample = samples[choice]
                    raw = sample["items"][code]
                    yield sample, code, {**raw, "state": "risk", "evidence": "人工确认异常。模型原文 " + raw["evidence"]}, choice
                elif view != "four":
                    sample = samples[view]
                    yield sample, code, {**sample["items"][code], "state": decision["state"]}, view
                elif decision["state"] == "unclear":
                    unclear.add((summary["key"], code))

    for group, code, item, view in evidence():
        dimension = (group["key"], code)
        if item["state"] == "unclear":
            unclear.add(dimension)
        if item["state"] != "risk" or dimension in flagged:
            continue
        flagged.add(dimension)
        t = group["times_ms"][item["frame"]-1]
        end = min(t+500, report["metrics"].get("video_duration_ms") or report["metrics"].get("duration_ms") or t + 500)
        origin = (group["subject"]["name"][:48] + " · ") if "region" in group else ""
        findings.append({"section": "visual", "severity": "warning", "code": "visual_" + code,
                         "title": LABELS[code] + "疑点", "detail": origin + item["evidence"],
                         **({"region_asset_id": group["subject"]["id"], "region_view": view} if origin else {}),
                         "start_ms": t, "end_ms": end, "shots": group["shots"], "pair": group["key"]})
    warnings += len(findings)
    return {**report, "findings": (tech + findings)[:LIMIT], "warnings": warnings,
            "truncated": report["errors"] + warnings > LIMIT, "visual": {
                **current,
                "risks": len(findings), "unclear": len(unclear - flagged)}}


def redact(view: dict) -> dict:
    """无资产权限时仅给提示计数、镜序与定位，隐藏模型可能转述的资产名称和复核文字。"""
    report = view.get("report")
    if report and report.get("visual"):
        report.pop("visual")
        report["visual_restricted"] = True
        report["reason"] = None
        for item in report["findings"]:
            if item["section"] == "visual":
                item.pop("region_asset_id", None)
                item.pop("region_view", None)
                item["detail"] = "需要资产读取权限才能查看视觉证据"
    return view
