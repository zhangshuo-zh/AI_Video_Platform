"""按对象和维度记录人工判断。策略只改变抽看优先级，不能改写模型证据或解除风险。"""
from __future__ import annotations

from datetime import datetime

from .encoding import snapshot_digest
from .service import CompositionInvalid
from .visual_evidence import HIDDEN_FACE, UNSEEN
from .visual_fusion import FULL, SIDES, views


def slot(item):
    return item["key"], item["asset_id"], item["code"]


def _eligible(sample, four, code, item):
    """允许审核人用三份完整证据中的单侧误报校准下一版，同一帧的两种裁法不投票。"""
    if (code not in ("face", "outfit") or sample["subject"]["kind"] != "character"
            or item["state"] != "unclear" or item["contradictions"]
            or item["states"].get("four") != "clear"
            or {item["states"].get(k) for k in ("crop", "full")} != {"risk", "clear"}):
        return None
    pair = views(sample)
    if not four or set(pair) != {"crop", "full"} or any(pair["crop"]["region"][s]["box"] == FULL for s in SIDES):
        return None
    for source in [four, *pair.values()]:
        text = source["items"][code]["evidence"]
        if UNSEEN.search(text) or HIDDEN_FACE.search(text) or "遮挡" in text:
            return None
    # 参考键含组号，跨镜只比同一角色、形态、内容、用途与模型，不按同名角色推断。
    ref, = sample["references"]
    return snapshot_digest(dict(subject=sample["subject"], code=code, model=sample["model"],
                                model_key=sample["model_key"], reference={k: v for k, v in ref.items() if k != "key"}))


def evidence(visual):
    groups = {g["key"]: g for g in visual["groups"]}
    regions = {(s["key"], s["subject"]["id"]): s for s in visual.get("regions", [])}
    for summary in visual.get("fusion", []):
        key, aid = summary["key"], summary["asset_id"]
        sample = regions[key, aid]
        group = groups.get(key)
        digest = snapshot_digest(dict(sample=sample, group=group))
        for code, item in summary["items"].items():
            yield (key, aid, code), digest, _eligible(sample, group, code, item), item


def retained(visual, entries):
    """重检技术项保留。重取证后只保留仍对应原回执的人工判断。"""
    if not entries:
        return {}
    digests = {sid: digest for sid, digest, _, _ in evidence(visual)}
    return {slot(f): f for f in entries if digests.get(slot(f)) == f["digest"]}


def record(visual, request, user_id):
    sid = request.key, request.asset_id, request.code
    match = next((entry for entry in evidence(visual) if entry[0] == sid), None)
    if not match:
        raise CompositionInvalid("本版没有对应的对象与检查项")
    _, digest, family, _ = match
    if request.calibrate and (not family or request.verdict != "angle"):
        raise CompositionInvalid("只有证据完整的角色或服装单视角分歧可作为正常变化样本")
    current = retained(visual, visual.get("feedback"))
    if request.verdict == "undo":
        if not current.pop(sid, None):
            raise CompositionInvalid("本项没有可撤回的反馈")
    else:
        current[sid] = dict(key=request.key, asset_id=request.asset_id, code=request.code,
                            digest=digest, verdict=request.verdict, calibrate=request.calibrate,
                            by=user_id, at=datetime.now().isoformat(timespec="seconds"))
    return {**visual, "feedback": list(current.values())}


def _examples(previous):
    if not previous or not previous.get("feedback"):
        return {}
    feedback = retained(previous, previous["feedback"])
    approved, veto = {}, set()
    for sid, _, family, _ in evidence(previous):
        note = feedback.get(sid)
        if family and note:
            if note["verdict"] != "angle":
                veto.add(family)
            elif note["calibrate"]:
                approved[family] = note["key"]
    return {k: v for k, v in approved.items() if k not in veto}


def queue(visual, previous=None, version=None):
    """跨版只将全幅独报、局部和四帧一致正常的条目标为可抽看。人工反馈总是优先。"""
    approved = _examples(previous)
    feedback = retained(visual, visual.get("feedback"))
    rows = []
    for sid, _, family, item in evidence(visual):
        note = feedback.get(sid)
        verdict = note and note["verdict"]
        source = None
        if item["state"] == "risk" or verdict == "issue":
            status = "risk"
        elif verdict == "angle":
            status = "reviewed"
        elif verdict:
            status = "pending"
        elif family in approved and item["states"]["full"] == "risk":
            status = "spot"
            source = {"version": version, "key": approved[family]}
        else:
            status = "pending" if item["state"] == "unclear" else "clear"
        rows.append(dict(key=sid[0], asset_id=sid[1], code=sid[2], status=status, source=source,
                         eligible=bool(family), feedback=note))
    return dict(items=rows, **{status: sum(r["status"] == status for r in rows)
                               for status in ("pending", "spot", "reviewed", "risk")})
