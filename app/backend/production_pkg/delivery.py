"""按项目交付目标取片。预演和正式成片分别维护自己的最新版本。"""
from __future__ import annotations

from repositories.production import production
from .state import DOING, DONE, FAILED, NEEDS, PENDING, _stage


def episode_deliveries(project_id: int, episode_id: int | None = None) -> dict[int, dict]:
    from services.artifact_state import load_artifact_states
    from services.media_selection import matches_output

    rows = production.delivery_candidates(project_id, episode_id)
    states = load_artifact_states((r for r in rows if r["id"] is not None), project_id=project_id)
    out: dict[int, dict] = {}
    for row in rows:
        target = row["delivery_mode"]
        entry = out.setdefault(row["episode_id"], {
            "versions": row["versions"], "delivery_mode": target,
            "preview_confirmed": False, "latest_version": 0, "latest_status": "",
            "media_ok": False, "signed": False, "delivered": False,
        })
        state = states.get(row["id"])
        usable = bool(state and matches_output(state, row))
        signed = bool(usable and state and state.whole_approved)
        if row["mode"] == "animatic":
            entry["preview_confirmed"] = usable and signed
        if row["mode"] == target:
            sign = state.whole_sign if state else None
            entry.update(quality_errors=row["quality_errors"] or 0, quality_warnings=row["quality_warnings"] or 0,
                         composition_id=row["composition_id"], job_id=row["id"],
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
    return [
        _stage("compose", status=phase, done=int(phase == DONE), total=1,
               failed=int(phase == FAILED), note=note),
        _stage("deliver", status=DONE if delivered else NEEDS if comp["versions"] else PENDING,
               done=int(delivered), total=1, pending=int(not delivered and bool(comp["versions"])),
               note=preview + delivery_note),
    ]
