"""复算同版同帧的两种视觉结论。拒绝不对应的影片、采样时间、参考图或模型。"""
import argparse
import json
from pathlib import Path

from journey_delivery import file_digest

RUBRIC = Path(__file__).resolve().parents[1] / "文档/assets/雨夜旧码头-参考图判据.json"
MODES = ("frames", "assisted")
LABELS = ("face", "outfit", "prop")


def compare(folder, rubric):
    inputs = rubric["inputs"]
    rows = []
    model_keys = set()
    times = {mode: {} for mode in MODES}
    for version, file, media in (("1", "visual-before", "review"), ("2", "visual-quality", "delivery")):
        data = json.loads((folder / f"{file}.json").read_text())
        assert str(data["version"]) == version
        assert data["sha256"] == inputs[media] == file_digest(folder / f"{media}.mp4")
        groups = data["report"]["visual"]["groups"]
        assert len(groups) == len(rubric[version])
        assert {g["key"] for g in groups} == rubric[version].keys() == inputs["groups"].keys()
        for group in groups:
            key = group["key"]
            other = group["comparison"]
            assert not other["references"] and group["references"]
            assert all(group[k] == other[k] for k in ("key", "model_key", "model", "times_ms", "shots", "kind"))
            model_keys.add(group["model_key"])
            expected = inputs["groups"][key]
            assert group["times_ms"] == expected["times_ms"]
            assert [r["sha256"] for r in group["references"]] == expected["references"]
            manual = rubric[version][key]
            assert group["items"].keys() == other["items"].keys()
            assert set(group["items"]) - {"motion"} == set(manual) - {"note"}
            for mode, result in zip(MODES, (other, group), strict=True):
                times[mode][version] = times[mode].get(version, 0) + result["elapsed_ms"]
            for code in LABELS:
                if code in manual:
                    row = dict(version=version, key=key, code=code, manual=manual[code],
                               frames=other["items"][code]["state"], assisted=group["items"][code]["state"])
                    assert {row[k] for k in ("manual", *MODES)} <= {"clear", "risk", "unclear"}
                    rows.append(row)
    assert len(model_keys) == 1
    return rows, times


def score(rows, mode):
    known = [r for r in rows if r["manual"] != "unclear"]
    return {
        "total": len(rows),
        "known": len(known),
        "correct": sum(r[mode] == r["manual"] for r in known),
        "false_alarm": sum(r["manual"] == "clear" and r[mode] == "risk" for r in known),
        "miss": sum(r["manual"] == "risk" and r[mode] == "clear" for r in known),
        "found": sum(r["manual"] == "risk" and r[mode] == "risk" for r in known),
        "unresolved": sum(r[mode] == "unclear" for r in known),
        "uncertain_total": sum(r[mode] == "unclear" for r in rows),
        "unsupported_alert": sum(r["manual"] == "unclear" and r[mode] == "risk" for r in rows),
        "unsupported_clear": sum(r["manual"] == "unclear" and r[mode] == "clear" for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="传 --visual-references 后生成的隔离验收目录")
    parser.add_argument("--rubric", type=Path, default=RUBRIC)
    args = parser.parse_args()
    rows, times = compare(args.folder, json.loads(args.rubric.read_text()))
    parts = {"all": rows}
    parts.update({code: [r for r in rows if r["code"] == code] for code in LABELS})
    parts.update({v: [r for r in rows if r["version"] == v] for v in ("1", "2")})
    results = {k: {m: score(part, m) for m in MODES} for k, part in parts.items()}
    output = dict(scores=results, elapsed_ms=times, pairs=rows)
    (args.folder / "visual-scores.json").write_text(json.dumps(output, ensure_ascii=False, indent=2)+"\n")
    print(results["all"], times)


if __name__ == "__main__":
    main()
