"""以平台的七种策略复算《雨夜旧码头》原片与增补组，结果不回写工作库。"""
import argparse
import json
from pathlib import Path

from journey_feedback_report import _apply
from journey_fusion_report import matched_evidence, pair_index, read, replay, verify_inputs
from journey_evaluation_cases import cases, run_case
from composition import visual_fusion as fusion
from composition.encoding import snapshot_digest
from journey_region_report import RUBRIC, SPEC
from composition import visual_evaluation as ev


def versions(root, out, supplement=True):
    regions = root/"region-quality-20261217"
    previous = root/"reference-quality-20261217"/"verified"
    index = pair_index(regions)
    truth = replay(regions, previous)
    assert truth == read(root/"fusion-quality-20261217"/"scores.json")["replay"]
    prior = None
    for v, video in [(1, "review"), (2, "delivery")]:
        groups, regions_used = {}, []
        for key, kind, _, _, _, pair, group in matched_evidence(regions, previous, v, index):
            if group is None and supplement:
                assert key == "10-10" and kind == "prop"
                group = read(out/f"detail-{v}-four.json")["result"]
                assert fusion.compatible(pair, group) and pair["references"] == group["references"]
            if group:
                groups[key] = group
            regions_used.append(pair)
        visual = dict(groups=list(groups.values()), regions=regions_used)
        visual["fusion"] = [fusion.fuse(r, groups.get(r["key"])) for r in regions_used]
        yield v, video, visual, prior, truth["rows"]
        if v == 1:
            prior = _apply(visual, "angle")


def historical(root, out, supplement=True):
    rows = []
    gold = read(RUBRIC)
    for v, video, visual, prior, truth in versions(root, out, supplement):
        for row in truth:
            if row["version"] != v:
                continue
            code, key = row["code"], row["key"]
            subject = "prop" if code == "prop" else "character"
            sample, = [r for r in visual["regions"] if r["subject"]["kind"] == subject and r["key"] == key]
            frozen = ev.capture(visual, key, sample["subject"]["id"], code, gold["inputs"][video], prior, v-1)
            note = (gold[str(v)].get(key) or read(SPEC)["additional"][key])["note"]
            rows.append(dict(origin="original", version=v, pair=key, code=code, truth=row["manual"],
                             note=note, category="occlusion" if row["manual"] == "unclear" else "general",
                             frozen=frozen))
    assert len(rows) == 22
    return rows


def additions(root, out, port):
    rows = []
    for case, modes in cases(root, out):
        samples = {k: run_case(root, out, case, k, port, False) for k in modes}
        assert all(samples.values()), case["name"]
        if len(modes) == 1:
            continue
        pair = fusion.retain(samples["full"], samples["crop"])
        visual = dict(groups=[samples["four"]], regions=[pair])
        media = snapshot_digest({k: read(out/(case["name"]+"-"+k+".json"))["digest"] for k in modes})
        frozen = ev.capture(visual, pair["key"], pair["subject"]["id"], case["code"], media)
        label = {k: case[k] for k in ("name", "truth", "code", "category", "note")}
        rows.append(dict(label, origin=case["source"], frozen=frozen))
    return rows


def evaluate(samples):
    rows = []
    for sample in samples:
        label = sample.copy()
        frozen = label.pop("frozen")
        result = ev.evaluate_sample(frozen, label["code"])
        rows.append(label | result)
    return rows


def pack(samples, frames):
    # 外观和服装往往共享输入。快照只保存一次，不把本次标签或策略预测放入证据。
    snapshots, labels = {}, []
    for sample in samples:
        label = sample.copy()
        frozen = label.pop("frozen")
        key = snapshot_digest(frozen)
        snapshots[key] = frozen
        labels.append(dict(label, ref=key))
    return dict(schema=1, frames=frames, snapshots=snapshots, labels=labels)


def unpack(data):
    if data["schema"] != 1 or len(data["labels"]) != 27:
        raise ValueError("需要含两版原片和 5 项增补的第 1 版样本包")
    samples = []
    for label in data["labels"]:
        item = label.copy()
        key = item.pop("ref")
        frozen = data["snapshots"][key]
        if snapshot_digest(frozen) != key or frozen["schema"] != 1:
            raise ValueError(f"快照摘要或版本不匹配 {key}")
        samples.append(dict(item, frozen=frozen))
    return samples, data["frames"]


def load(args):
    root, out = args.root, args.out
    out.mkdir(exist_ok=True, parents=True)
    if args.from_library:
        return unpack(read(root))
    (out/"evidence").mkdir(exist_ok=True)
    frames = verify_inputs(root/"region-quality-20261217", root/"rain-repair-20261216"/"refs", out/"original")
    assert frames == read(root/"fusion-quality-20261217"/"scores.json")["verified_frames"]
    extra = [] if args.history_only else additions(root, out, args.port)
    return historical(root, out, not args.history_only) + extra, frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--port", type=int, default=11693)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--history-only", action="store_true")
    modes.add_argument("--from-library", action="store_true", help="root 为冻结样本 JSON，只复算策略")
    args = parser.parse_args()
    samples, frames = load(args)
    out = args.out
    combined = evaluate(samples)
    original = [r for r in combined if r["origin"] == "original"]
    extra = [r for r in combined if r["origin"] != "original"]
    assert len(original) == 22 and all(r["version"] == 1 + i // 11 for i, r in enumerate(original))
    assert len({r["model_key"] for r in combined}) == 1
    def scores(items):
        return ev.compare(items, common=True)["strategies"]
    table = dict(original=scores(original), extra=scores(extra), all=scores(combined),
                 before=scores(original[:11]), after=scores(original[11:]),
                 prop=scores([x for x in combined if x["code"] == "prop"]),
                 people=scores([x for x in combined if x["code"] != "prop"]))
    if extra and not args.from_library:
        assert all(s["total"] == 25 for s in table["all"])
        assert next(x for x in table["after"] if x["strategy"] == "calibrated")["spot"] == 2
        (out/"samples.json").write_text(json.dumps(pack(samples, frames), ensure_ascii=False, indent=2))
    table["prop_available"] = ev.compare([x for x in combined if x["code"] == "prop"])["strategies"]
    table["original_available"] = ev.compare(original)["strategies"]
    evidence = ev.compare(combined, False)
    for s in table["all"]:
        print(*(s[k] for k in ("strategy", "total", "hit", "false_alarm", "pending", "spot", "calls", "elapsed_ms")))
    name = "history.json" if args.history_only else "scores.json"
    (out/name).write_text(json.dumps(dict(tables=table, evidence=evidence, frames=frames), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
