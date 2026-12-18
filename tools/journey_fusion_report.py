"""按原片、时间点和参考摘要复算多视角策略。实跑和历史回放分开。"""
import argparse
import base64
import hashlib
import time
import json
import sys
from pathlib import Path

from journey_delivery import file_digest
from journey_reference_report import RUBRIC, score
from journey_region_report import SPEC, collect, read, region_pairs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/backend"))
from composition import visual_fusion as vf, visual_plan
from composition.visual_frames import extract_frame
from composition.visual_regions import Region


def _plan(folder, version, metrics, digest):
    journey = read(folder / "journey.json")
    comp = (journey if version == 1 else journey["rework"])["composition"]
    assert comp["sha256"] == digest and comp["version"] == version
    return {plan["key"]: plan for plan in visual_plan.plan(comp["timeline"], metrics)}


def pair_index(root):
    idx = {}
    for source, kind in (("acceptance", "character"), ("neutral", "prop")):
        for row in read(root / source / "region-pairs.json"):
            sample = row["result"]
            if sample["subject"]["kind"] == kind:
                idx[row["version"], sample["key"], kind, row["mode"]] = sample
    assert len(idx) == 28
    return idx


def verify_inputs(root, refs, output):
    """从签出 MP4 重新取帧，逐字节核对历史输入并保存离线证据。"""
    output.mkdir(exist_ok=True, parents=True)
    hashes = {}
    for (version, key, kind, mode), sample in pair_index(root).items():
        image = refs / ("07.png" if kind == "character" else "10.png")
        assert file_digest(image) == sample["references"][0]["sha256"]
        media = "review.mp4" if version == 1 else "delivery.mp4"
        for side in vf.SIDES:
            window = sample["region"][side]
            frame = window["frame"]
            suffix = "" if mode == "full" else "-" + kind
            filename = f"{version}-{key}{suffix}-{frame}.jpg"
            if filename in hashes:
                continue
            value = extract_frame(root / "acceptance" / media, sample["times_ms"][frame-1],
                                  time.monotonic()+20, window["box"])
            data = base64.b64decode(value)
            assert data == (root / "evidence" / filename).read_bytes(), filename
            hashes[filename] = hashlib.sha256(data).hexdigest()
            (output / filename).write_bytes(data)
    assert len(hashes) == 52
    return hashes


def _route(plan, base, region, history):
    return vf.adaptive_step(history, plan, region, base["references"], base["model_key"])


def _union(a, b):
    return "risk" if "risk" in (a, b) else "unclear" if "unclear" in (a, b) else "clear"


def _metrics(rows, modes):
    return {mode: score(rows, mode) for mode in modes}


def matched_evidence(root, previous, version, idx):
    """按冻结计划配对全幅、局部与带图四帧，供策略对照和反馈复验共用。"""
    file = "visual-before" if version == 1 else "visual-quality"
    saved = read(previous / f"{file}.json")
    plan = _plan(root / "acceptance", version, saved["report"]["metrics"], saved["sha256"])
    groups = {g["key"]: visual_plan.with_subjects(g, plan[g["key"]]) for g in saved["report"]["visual"]["groups"]}
    for pair in region_pairs():
        key, kind = pair["key"], pair["kind"]
        base, crop = [idx[version, key, kind, mode] for mode in ("full", "crop")]
        assert vf.paired(base, crop) and base["subject"] in [
            {k: t[k] for k in ("id", "name", "kind")} for t in plan[key]["targets"]]
        anchor = groups.get(key)
        if anchor:
            assert vf.compatible(base, anchor) and base["references"][0] in anchor["references"]
        paired = vf.retain(base, crop)
        yield key, kind, plan, base, crop, paired, anchor


def replay(root, previous):
    original, _ = collect(root / "acceptance", previous)
    props, _ = collect(root / "neutral", previous, "prop")
    truth = {(r["version"], r["key"], r["code"]): r["manual"] for r in original + props}
    idx = pair_index(root)
    rows = []
    elapsed = dict(full=0, crop=0, extra=0)
    followups = []
    for version in (1, 2):
        for key, kind, plan, base, crop, paired, anchor in matched_evidence(root, previous, version, idx):
            merged = vf.fuse(paired, anchor)
            if kind == "prop":
                region = Region(**crop["region"])
                assert _route(plan[key], base, region, []).model_dump() == base["region"]
                # 额外推理的决定只能依赖全幅证据，不能读取评分判据或局部结论。
                follow = _route(plan[key], base, region, [base])
                result = paired if follow else base
                assert _route(plan[key], base, region, [result]) is None
                elapsed["full"] += base["elapsed_ms"]
                elapsed["crop"] += crop["elapsed_ms"]
                if follow:
                    assert follow == region
                    followups.append([version, key])
                    elapsed["extra"] += crop["elapsed_ms"]
                chosen = vf.fuse(result)
            for code, item in merged["items"].items():
                a, b = (g["items"][code]["state"] for g in (base, crop))
                row = dict(version=version, key=key, code=code, manual=truth[version, key, code], full=a, crop=b,
                           union=_union(a, b), fused=item["state"], decision=item)
                if anchor:
                    assert "four" in item["states"]
                    row["four"] = anchor["items"][code]["state"]
                if kind == "prop":
                    row.update(adaptive=chosen["items"][code]["state"], added=bool(follow))
                rows.append(row)
    assert len(rows) == len(truth) == 22
    modes = ("full", "crop", "union", "fused")
    scores = {c: _metrics([r for r in rows if r["code"] == c],
                          (*modes, "adaptive" if c == "prop" else "four")) for c in ("face", "outfit", "prop")}
    return dict(scores=scores, prop_ms=elapsed, followups=followups, rows=rows)


def live(folder, previous_samples):
    gold, extra = read(RUBRIC), read(SPEC)["additional"]
    rows = []
    elapsed = dict(full=0, extra=0)
    for v, stamp, media in ((1, "before", "review"), (2, "after", "delivery")):
        data = read(folder / f"fusion-{stamp}.json")
        assert data["version"] == v and data["sha256"] == gold["inputs"][media] == file_digest(folder / f"{media}.mp4")
        vis = data["report"]["visual"]
        plan = _plan(folder, v, data["report"]["metrics"], data["sha256"])
        assert not vis["groups"] and len(vis["regions"]) == len(vis["fusion"]) == 3
        for pair in region_pairs("prop"):
            key = pair["key"]
            region, = [g for g in vis["regions"] if g["key"] == key]
            decision, = [d for d in vis["fusion"] if d["key"] == key]
            assert vf.fuse(region) == decision
            samples = vf.views(region)
            base = samples["full"]
            requested = Region(**previous_samples[v, key, "prop", "crop"]["region"])
            assert _route(plan[key], base, requested, []).model_dump() == base["region"]
            assert bool(_route(plan[key], base, requested, [base])) == ("crop" in samples)
            assert _route(plan[key], base, requested, [region]) is None
            for mode, sample in samples.items():
                prior = previous_samples[v, key, "prop", mode]
                assert vf.paired(sample, prior) and sample["region"] == prior["region"]
                elapsed["full" if mode == "full" else "extra"] += sample["elapsed_ms"]
            truth = extra[key][stamp] if key in extra else gold[str(v)][key]["prop"]
            item = decision["items"]["prop"]
            rows.append(dict(version=v, key=key, manual=truth, full=base["items"]["prop"]["state"],
                             added="crop" in samples, adaptive=item["state"], decision=item,
                             evidence={k: s["items"]["prop"]["evidence"] for k, s in samples.items()}))
    return dict(scores=_metrics(rows, ("full", "adaptive")), prop_ms=elapsed, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regions", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", type=Path)
    parser.add_argument("--refs", type=Path, help="提供 07.png 和 10.png 时逐帧核对输入")
    args = parser.parse_args()
    data = {"replay": replay(args.regions, args.previous)}
    if args.live:
        data["live"] = live(args.live, pair_index(args.regions))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    if args.refs:
        data["verified_frames"] = verify_inputs(args.regions, args.refs, args.output.parent/"evidence")
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print("历史补查", data["replay"]["followups"], data["replay"]["prop_ms"])
    if args.live:
        print("本轮实测", data["live"]["scores"], data["live"]["prop_ms"])


if __name__ == "__main__":
    main()
