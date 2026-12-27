"""按项目交付目标取片。预演和正式成片分别维护自己的最新版本。"""
from __future__ import annotations

from repositories.production import production
from .state import DOING, DONE, FAILED, NEEDS, PENDING, _stage


QUALITY_LABEL = {"unchecked": "尚未质检", "stale": "质检已失效", "failed": "质检异常或未完成",
                 "pending": "质检待复核", "passed": "质检通过"}


def _quality_status(row, usable: bool) -> str:
    """核对数据库中的报告快照。打包时仍由交付中心检查原件、签字和未结问题。"""
    if not usable:
        return "unavailable"
    if not row["quality_snapshot"]:
        return "unchecked"
    from composition.quality import report_matches

    source = {**dict(row), "id": row["composition_id"], "params_json": row["source_params"]}
    if not report_matches(source, row["quality_snapshot"], row["quality_source"]):
        return "stale"
    if row["quality_errors"] or row["truncated"] != 0 or row["decoded"] != 1:
        return "failed"
    if row["quality_warnings"] and not row["confirmed_at"]:
        return "pending"
    return "passed"


def episode_deliveries(project_id: int, episode_id: int | None = None, *,
                       with_evidence: bool = True) -> dict[int, dict]:
    from services.artifact_state import load_artifact_states
    from services.media_selection import matches_output

    rows = production.delivery_candidates(project_id, episode_id, with_evidence=with_evidence)
    states = load_artifact_states((r for r in rows if r["id"] is not None), project_id=project_id)
    out: dict[int, dict] = {}
    for row in rows:
        target = row["delivery_mode"]
        entry = out.setdefault(row["episode_id"], {
            "versions": row["versions"], "delivery_mode": target,
            "preview_confirmed": False, "latest_version": 0, "latest_status": "",
            "media_ok": False, "signed": False, "delivered": False, "quality_status": "unavailable",
        })
        state = states.get(row["id"])
        usable = bool(state and matches_output(state, row))
        signed = bool(usable and state and state.whole_approved)
        if row["mode"] == "animatic":
            entry["preview_confirmed"] = usable and signed
        if row["mode"] == target:
            sign = state.whole_sign if state else None
            if with_evidence:
                entry.update(quality_status=_quality_status(row, usable), package_revision=row["package_revision"],
                             quality_errors=row["quality_errors"] or 0, quality_warnings=row["quality_warnings"] or 0)
            entry.update(composition_id=row["composition_id"], job_id=row["id"],
                         returned=bool(usable and sign and sign["decision"] in ("returned", "rejected")),
                         latest_version=row["version"] or 0, latest_status=row["status"] or "",
                         media_ok=usable, signed=signed, delivered=usable and signed)
    return out


def last_signed_cut(project_id: int, episode_id: int):
    """新一版尚未签字时，仍用上一条有效的交付快照作对照。"""
    from repositories.compositions import compositions
    from services.artifact_state import load_artifact_states
    from services.media_selection import matches_output

    candidates = production.signed_candidates(project_id, episode_id)
    for start in range(0, len(candidates), 12):
        page = candidates[start:start + 12]
        states = load_artifact_states(page, project_id=project_id)
        for row in page:
            state = states[row["id"]]
            if state.whole_approved and matches_output(state, row):
                return compositions.get(row["composition_id"])
    return None


def delivery_stages(comp: dict) -> list[dict]:
    target = "动态故事板" if comp["delivery_mode"] == "animatic" else "正式成片"
    preview = "预演已确认，" if comp["preview_confirmed"] and target == "正式成片" else ""
    version = comp["latest_version"]
    status = comp["latest_status"]
    if not version:
        phase, note = PENDING, f"尚未合成{target}"
    elif comp["media_ok"]:
        phase, note = DONE, f"{target} v{version} 已合成"
    elif status == "succeeded":
        phase, note = FAILED, f"{target} v{version} 产物不可用"
    elif status in ("queued", "starting", "running", "cancel_requested"):
        phase, note = DOING, f"{target} v{version} 合成中"
    else:
        phase, note = FAILED, f"{target} v{version} 未成功，请检查作业"
    delivered = comp["delivered"]
    delivery_note = (f"{target} v{version} 已签字" if delivered else
                     f"{target} v{version} 已退回，请查看审核意见" if comp.get("returned") else
                     f"{target} v{version} 等待当版签字" if comp["media_ok"] else note)
    if comp["quality_status"] in QUALITY_LABEL:
        delivery_note += " · " + QUALITY_LABEL[comp["quality_status"]]
    if comp.get("package_revision"):
        delivery_note += f" · 出包记录 D{comp['package_revision']:02d}"
    elif delivered and "package_revision" in comp:
        delivery_note += " · 暂无批次"
    return [
        _stage("compose", status=phase, done=int(phase == DONE), total=1,
               failed=int(phase == FAILED), note=note),
        _stage("deliver", status=DONE if delivered else NEEDS if comp["versions"] else PENDING,
               done=int(delivered), total=1, pending=int(not delivered and bool(comp["versions"])),
               note=preview + delivery_note),
    ]
