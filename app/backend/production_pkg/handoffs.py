"""在已有阶段、当前镜头与交付事实之上提供可直达的制作入口，无额外查询。"""
from __future__ import annotations

from .episode_progress import EpisodeProgress
from .delivery import QUALITY_LABEL
from .state import DOING, FAILED, NEEDS, PENDING


def production_handoffs(progress: EpisodeProgress, stages: list[dict], delivery: dict,
                        attention: dict[int, str], audio: dict, *, novel_only: bool = False) -> list[dict]:
    stage = {s["key"]: s for s in stages}
    mode = delivery["delivery_mode"]
    items = [{"kind": "attention", "job_id": jid, "attention_kind": reason,
              "note": ("核对供应商账单，保留本次作业结果" if reason == "billing"
                       else "先核对结果与费用，避免重复提交")}
             for jid, reason in attention.items()]
    parse = stage["parse"]
    if parse["status"] in (FAILED, NEEDS, DOING):
        items.append({"kind": "running" if parse["status"] == DOING else "parse", "note": parse["note"]})
    elif novel_only and not progress.total and parse["status"] == PENDING:
        items.append({"kind": "novel", "note": parse["note"]})
    elif not progress.total:
        items.append({"kind": "storyboard", "note": "从文稿拆解或手动添加第一镜"}
                     if stage["script"]["done"] else {"kind": "script", "note": "先导入原稿或新建文档"})

    # 动态故事板可走静帧路线，不要求先给每一镜制作视频。
    items.extend(t for t in progress.handoffs if mode == "standard" or t["kind"] == "running")
    for kind, counts in sorted(audio.items()):
        drafts, failed = counts.get("draft", 0), counts.get("failed", 0)
        if drafts or failed:
            items.append({"kind": "audio", "audio_kind": kind, "note": f"草稿 {drafts} 条，失败 {failed} 条"})
        if counts.get("queued"):
            items.append({"kind": "audio_running", "audio_kind": kind, "note": f"{counts['queued']} 条排队或执行中"})

    target = {"composition_id": delivery.get("composition_id"), "job_id": delivery.get("job_id"), "mode": mode}
    if delivery["latest_version"]:
        errors, warnings = delivery.get("quality_errors", 0), delivery.get("quality_warnings", 0)
        quality = delivery["quality_status"]
        if quality in ("stale", "failed", "pending") or (delivery["delivered"] and quality == "unchecked"):
            note = f"v{delivery['latest_version']} · {QUALITY_LABEL[quality]}"
            if quality in ("failed", "pending") and (errors or warnings):
                note += f" · {errors} 项异常，{warnings} 项提示待复核"
            items.append({**target, "kind": "quality", "note": note})
        if delivery["delivered"]:
            action = "delivered"
            target["package_revision"] = delivery["package_revision"]
        elif delivery["media_ok"]:
            action = "returned" if delivery.get("returned") else "sign"
        elif stage["compose"]["status"] == DOING:
            action = "composing"
        else:
            action = "diagnose"
        if action != "diagnose" or target["job_id"] not in attention:
            items.append({**target, "kind": action, "note": stage["deliver"]["note"]})
    elif progress.total and (mode == "animatic" or (
            progress.succeeded == progress.total and not stage["review"]["pending"])):
        # 只推荐打开预检。锁定选片、音轨、实际可解码性仍由成片中心校验。
        items.append({"mode": mode, "kind": "compose", "note": stage["compose"]["note"]})
    return items
