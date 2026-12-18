"""同版同对象的视角对照。原始回执保留，决策和补查只读取当时已有的证据。"""
from __future__ import annotations

import re

from .service import CompositionInvalid
from .visual_evidence import contradicts_clear
from .visual_regions import Region, Window, subject_for

FULL = [0, 0, 1000, 1000]
SIDES = ("left", "right")
# 仅用于提示可能矛盾，不能据此生成风险或判定通过。物件与收纳容器可能互补。
_CONTAINER = re.compile("箱|包|盒|套筒|刀鞘|剑鞘|枪套|收纳袋")
_OBJECT = re.compile("乐器|琴|笛|吉他|枪|剑|刀|斧|伞|弓|相机|望远镜|书本|眼镜|手机|手表|表盘|钥匙")
_LEGACY = re.compile(r"图[12]「([^「」]+)」图[34]「([^「」]+)」(?:参照「([^「」]+)」)? (.+)")


def view_of(sample):
    return "full" if all(sample["region"][s]["box"] == FULL for s in SIDES) else "crop"


def compatible(a, b):
    return all(a[k] == b[k] for k in ("key", "kind", "shots", "times_ms", "model_key", "model"))


def paired(a, b):
    return (compatible(a, b) and a["subject"] == b["subject"] and a["references"] == b["references"]
            and a["region"]["asset_id"] == b["region"]["asset_id"]
            and all(a["region"][s]["frame"] == b["region"][s]["frame"] for s in SIDES))


def views(sample):
    result = {view_of(sample): sample}
    other = sample.get("other_view")
    if other and paired(sample, other) and view_of(other) not in result:
        result[view_of(other)] = other
    return result


def retain(previous, sample):
    """最多保留一层异视角。换模型、对象、参考或帧号后重新配对。"""
    current = {k: v for k, v in sample.items() if k != "other_view"}
    if previous and paired(previous, current):
        opposite = "crop" if view_of(current) == "full" else "full"
        other = views(previous).get(opposite)
        if other:
            current["other_view"] = {k: v for k, v in other.items() if k != "other_view"}
    return current


def _notes(item):
    if "observations" in item:
        obs = item["observations"]
        return obs["left"], obs["right"], obs.get("reference", ""), obs["reason"]
    old = _LEGACY.fullmatch(item["evidence"])
    return old.groups("") if old else ("", "", "", "")


def contradiction(item, code):
    left, right, ref, reason = _notes(item)
    if item["state"] == "clear":
        if contradicts_clear(reason):
            return "理由写出了差异，结论却未报疑点"
        if code == "prop" and ref and _CONTAINER.search(ref):
            if any(_OBJECT.search(x) and not _CONTAINER.search(x) for x in (left, right)):
                return "画面描述的是物件，参考描述的是容器，请核对收纳状态"
        if reason.rstrip().endswith(("：", ":", "为", "是", "与", "但", "和", "、")):
            return "判断依据似乎未写完"
    if item["state"] == "risk" and re.fullmatch(r"(?:左右|两侧|两图)?(?:完全一致|无明显差异|没有冲突)[。！]?", reason):
        return "理由未指出差异，结论却报了疑点"
    return ""


def needs_crop(sample):
    item = sample["items"]["prop"]
    return (item["state"] == "unclear" or
            (item["state"] == "clear" and bool(contradiction(item, "prop"))))


def adaptive_step(history, group, region, refs, model_key):
    """一次请求最多决定一个视角。只有已保存的同参全幅可以触发补查。"""
    target = subject_for(group, region, refs)
    if target["kind"] != "prop" or len(refs) != 1 or all(getattr(region, s).box == FULL for s in SIDES):
        raise CompositionInvalid("按需检查须选择道具、一张对应参考图，并至少框选一侧")
    full = Region(asset_id=region.asset_id, left=Window(frame=region.left.frame, box=FULL),
                  right=Window(frame=region.right.frame, box=FULL))
    saved = next((g for g in history if g["key"] == group["key"] and g["subject"] == target), None)
    if (not saved or saved["model_key"] != model_key or saved["references"] != refs
            or any(saved[k] != group[k] for k in ("kind", "shots", "times_ms"))):
        return full
    pair = views(saved)
    base = pair.get("full")
    if not base or base["region"] != full.model_dump():
        return full
    if not needs_crop(base) or pair.get("crop", {}).get("region") == region.model_dump():
        return None
    return region


def _anchor(group, sample):
    """只有四帧带图且该类别唯一、对象与选图一致，才能当作此对象的依据。"""
    if not group or not compatible(group, sample) or not sample["references"]:
        return False
    subject = sample["subject"]
    candidates = [r for r in group.get("references", []) if r["kind"] == subject["kind"]]
    return (candidates == sample["references"] and candidates[0]["asset_id"] == subject["id"]
            and group.get("subject_ids", {}).get(subject["kind"]) == [subject["id"]])


def _decision(samples, code):
    items = {name: sample["items"][code] for name, sample in samples.items() if code in sample["items"]}
    states = {name: item["state"] for name, item in items.items()}
    notes = {name: contradiction(item, code) for name, item in items.items() if name != "four"}
    issues = {k: v for k, v in notes.items() if v}
    conflict = bool(issues) or {"risk", "clear"} <= set(states.values())
    risk = next((k for k in ("four", "full", "crop") if states.get(k) == "risk"), None)
    source = risk or next((k for k in ("four", "full", "crop") if k in states), "crop")
    if risk == "four":
        state, reason = "risk", "保留四帧疑点"
    elif risk and code in ("face", "outfit") and states.get("four") == "clear":
        # 同一对帧换框仍是同一份证据，不能算两票。
        state, reason = "unclear", "两帧与带图四帧分歧，请回看角度、遮挡和衣领"
    elif risk == "crop" and states.get("full") == "clear" and "full" not in issues:
        state, reason = "unclear", "仅裁切后报疑点，请核对框外信息"
    elif risk:
        state = "risk"
        reason = "保留道具疑点" if code == "prop" else "保留外观或服装疑点"
    elif issues or "unclear" in states.values():
        state, reason = "unclear", "依据不完整，请人工复核"
    else:
        state, reason = "clear", "现有证据未见疑点"
    return dict(state=state, source=source, frame=items[source]["frame"], reason=reason, states=states,
                conflict=conflict, contradictions=issues)


def fuse(sample, group=None):
    samples = views(sample)
    if _anchor(group, sample):
        samples["four"] = group
    items = {key: _decision(samples, key) for key in sample["items"]}
    return {"key": sample["key"], "asset_id": sample["subject"]["id"], "items": items,
            "elapsed_ms": sum(s["elapsed_ms"] for k, s in samples.items() if k != "four")}
