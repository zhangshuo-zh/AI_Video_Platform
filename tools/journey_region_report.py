"""核验《雨夜旧码头》局部对照。两帧全幅与局部可直接配对，旧四帧另列。"""

import argparse
import json
from pathlib import Path

from journey_delivery import file_digest
from journey_reference_report import LABELS, RUBRIC, score

SPEC = RUBRIC.with_name("雨夜旧码头-局部判据.json")
MODES = ("full", "crop")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def region_pairs(scope="all"):
    return [p for p in read(SPEC)["pairs"] if scope != "prop" or p["kind"] == "prop"]


def collect(folder: Path, previous: Path | None = None, scope="all"):
    targets = region_pairs(scope)
    spec, gold = read(SPEC), read(RUBRIC)
    pairs = read(folder / "region-pairs.json")
    index = {
        (r["version"], r["result"]["key"], r["result"]["subject"]["kind"], r["mode"]): r["result"] for r in pairs
    }
    assert len(index) == len(pairs) == 4 * len(targets)
    rows, identities = [], set()
    times = {mode: {} for mode in MODES}
    for version, media, stamp in ((1, "review", "before"), (2, "delivery", "after")):
        video_hash = gold["inputs"][media]
        assert file_digest(folder / f"{media}.mp4") == video_hash
        end = read(folder / f"regions-{stamp}.json")
        assert end["sha256"] == video_hash and end["version"] == version
        visual = end["report"]["visual"]
        latest = {(g["key"], g["subject"]["kind"]): g for g in visual["regions"]}
        assert not visual["groups"] and len(visual["regions"]) == len(latest) == len(targets)
        old = {}
        if previous:
            prior = read(previous / ("visual-before.json" if version == 1 else "visual-quality.json"))
            assert prior["sha256"] == video_hash and prior["version"] == version
            old = {g["key"]: g for g in prior["report"]["visual"]["groups"]}
        for position, pair in enumerate(targets):
            key, kind = pair["key"], pair["kind"]
            extra = spec["additional"].get(key)
            manual = {"prop": extra[stamp]} if extra else gold[str(version)][key]
            checks = ["prop"] if kind == "prop" else ["face", "outfit"]
            sample = extra or gold["inputs"]["groups"][key]
            expected = gold["inputs"]["groups"]["6-10" if kind == "prop" else "6-7"]["references"]
            full, crop = [index[version, key, kind, m] for m in MODES]
            assert all(
                full[k] == crop[k]
                for k in ("key", "shots", "times_ms", "model_key", "model", "references", "subject")
            )
            assert latest[key, kind] == (full if position % 2 else crop)
            assert [r["sha256"] for r in full["references"]] == expected
            assert full["times_ms"] == sample["times_ms"]
            if previous and not extra:
                assert all(full[k] == old[key][k] for k in ("key", "shots", "times_ms", "model_key", "model"))
                assert [r["sha256"] for r in old[key]["references"]] == sample["references"]
            identities.add((full["model_key"], full["model"]))
            for mode, g in zip(MODES, (full, crop), strict=True):
                assert g["subject"]["id"] == g["region"]["asset_id"] == g["references"][0]["asset_id"]
                assert g["subject"]["kind"] == g["references"][0]["kind"] == kind
                assert set(g["items"]) == set(checks)
                assert all(
                    item["frame"] in (2, 3) and item["state"] in ("clear", "risk", "unclear")
                    for item in g["items"].values()
                )
                for frame, side in enumerate(("left", "right"), 2):
                    box = [0, 0, 1000, 1000] if mode == "full" else pair[side]
                    assert g["region"][side] == dict(frame=frame, box=box)
                times[mode][stamp] = times[mode].get(stamp, 0) + g["elapsed_ms"]
            for code in checks:
                row = dict(
                    version=version,
                    key=key,
                    code=code,
                    manual=manual[code],
                    full=full["items"][code]["state"],
                    crop=crop["items"][code]["state"],
                )
                if previous and not extra:
                    row["previous"] = old[key]["items"][code]["state"]
                assert set(row[m] for m in ("manual", "full", "crop")) <= {"risk", "unclear", "clear"}
                rows.append(row)
    assert len(identities) == 1 and len(rows) == (6 if scope == "prop" else 22)
    return rows, times


def summary(rows):
    original = [r for r in rows if r["key"] != "10-10"]
    parts = dict(original=original, with_lock=rows, lock=[r for r in rows if r["key"] == "10-10"])
    parts.update({code: [r for r in original if r["code"] == code] for code in LABELS})
    parts.update({v: [r for r in original if r["version"] == i] for i, v in enumerate(("before", "after"), 1)})
    return {
        name: {m: score(subset, m) for m in (*MODES, "previous") if all(m in r for r in subset)}
        for name, subset in parts.items() if subset
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--previous", type=Path, help="可选，上一轮同权重的 verified 结果目录")
    parser.add_argument("--scope", choices=("all", "prop"), default="all", help="与检查范围一致")
    args = parser.parse_args()
    rows, times = collect(args.folder, args.previous, args.scope)
    scores = summary(rows)
    output = dict(scores=scores, elapsed_ms=times, pairs=rows)
    (args.folder / "region-scores.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    print("原样本", scores["original"], "仅锁扣", scores["lock"], "用时", times)


if __name__ == "__main__":
    main()
