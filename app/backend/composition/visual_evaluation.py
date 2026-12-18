"""质检回执离线复算。输入仅含既有证据，人工判据在决策完成后参与评分。"""
from __future__ import annotations

from . import visual_feedback as feedback, visual_fusion as fusion
from .encoding import snapshot_digest
from .service import CompositionInvalid

STRATEGIES = ("full", "crop", "four", "union", "fusion", "calibrated", "economy")
CATEGORIES = {"identity": "face", "wardrobe": "outfit", "damage": "prop"}


def capture(visual, key, asset_id, code, media, previous=None, version=None):
    """截取一个对象的原始回执。剔除本次人工反馈，防止把标签当成预测。"""
    pair = next((x for x in visual.get("regions", []) if x["key"] == key and x["subject"]["id"] == asset_id), None)
    if not pair or code not in pair["items"]:
        raise CompositionInvalid("未找到对应对象的检查证据，请先检查本组")
    group = next((x for x in visual["groups"] if x["key"] == key), None)
    merged = fusion.fuse(pair, group)
    anchor = None
    if group and "four" in merged["items"][code]["states"]:
        anchor = {k: v for k, v in group.items() if k != "comparison"}
    frozen = {"groups": [anchor] if anchor else [], "regions": [pair], "fusion": [merged]}
    queue = feedback.queue(frozen, previous, version)
    row = next(x for x in queue["items"] if x["code"] == code)
    return dict(pair=pair, anchor=anchor, source=row["source"], media=media, schema=1)


def _strategies(pair, four, code, source):
    samples = fusion.views(pair)
    decision = fusion.fuse(pair, four)["items"][code]
    states = decision["states"]
    results = {k: (state, [k]) for k, state in states.items()}
    if "full" in states and "crop" in states:
        both = [states["full"], states["crop"]]
        union = "risk" if "risk" in both else "unclear" if "unclear" in both else "clear"
        results["union"] = (union, ["full", "crop"])
    results["fusion"] = (decision["state"], list(states))
    spot = source and decision["state"] == "unclear" and code in ("face", "outfit")
    results["calibrated"] = ("spot" if spot else decision["state"], list(states))
    if code in ("face", "outfit") and "four" in states:
        results["economy"] = results["four"]
    if code == "prop" and "full" in samples and len(pair["references"]) == 1:
        base = {k: v for k, v in samples["full"].items() if k != "other_view"}
        if not fusion.needs_crop(base):
            results["economy"] = (fusion.fuse(base)["items"][code]["state"], ["full"])
        elif "crop" in samples:
            results["economy"] = (fusion.fuse(pair)["items"][code]["state"], ["full", "crop"])
    return results


def evaluate_sample(evidence, code):
    pair, anchor, source = (evidence[k] for k in ("pair", "anchor", "source"))
    predictions = _strategies(pair, anchor, code, source)
    raw = fusion.views(pair)
    if anchor:
        raw["four"] = anchor
    receipts = {}
    for view, sample in raw.items():
        # 同一次角色检查同时产出外观与服装。四帧也可同时覆盖人物和道具。
        call = snapshot_digest(dict(sha256=evidence["media"], receipt=sample))
        item = sample["items"][code]
        receipts[view] = dict(call=call, elapsed_ms=sample["elapsed_ms"], state=item["state"],
                              frame=item["frame"], evidence=item["evidence"])
    return dict(model=pair["model"], model_key=pair["model_key"], subject=pair["subject"]["name"],
                media=evidence["media"], shots=pair["shots"], times_ms=pair["times_ms"],
                references=pair["references"], source=source, receipts=receipts,
                predictions={k: dict(state=s, views=views) for k, (s, views) in predictions.items()})


def _rate(n, base):
    return round(n / base, 6) if base else None


def score(rows, strategy):
    """阳性分母包括未判和抽看。难判真值单列，缺少所需视角不参与该策略计分。"""
    calls = {}
    positive = negative = hit = false_alarm = missed = unknown = unsafe_clear = unsupported_alert = 0
    pending = spot = alerts = 0
    for row in rows:
        choice = row["predictions"].get(strategy)
        if not choice:
            continue
        for name in choice["views"]:
            view = row["receipts"][name]
            calls[view["call"]] = view["elapsed_ms"]
        state = choice["state"]
        pending += state == "unclear"
        spot += state == "spot"
        alerts += state == "risk"
        if row["truth"] == "risk":
            positive += 1
            hit += state == "risk"
            missed += state == "clear"
        elif row["truth"] == "clear":
            negative += 1
            false_alarm += state == "risk"
        else:
            unknown += 1
            unsafe_clear += state == "clear"
            unsupported_alert += state == "risk"
    total = positive + negative + unknown
    return dict(strategy=strategy, total=total, skipped=len(rows)-total, positive=positive, negative=negative,
                hit=hit, missed=missed, positive_unresolved=positive-hit-missed, false_alarm=false_alarm,
                recall=_rate(hit, positive), false_positive_rate=_rate(false_alarm, negative), unknown=unknown,
                unsafe_clear=unsafe_clear, unsupported_alert=unsupported_alert, alerts=alerts, pending=pending,
                spot=spot, review=alerts+pending, calls=len(calls), elapsed_ms=sum(calls.values()))


def compare(rows, common=False):
    same = [r for r in rows if all(k in r["predictions"] for k in STRATEGIES)]
    included = same if common else rows
    return dict(count=len(rows), common_count=len(same), common=common,
                strategies=[score(included, k) for k in STRATEGIES], items=included)
