"""雨夜旧码头反馈验收。只录入旧版两条正常变化，冻结新版队列后按原判据计分。"""
import argparse
import json
import time
from pathlib import Path
from types import SimpleNamespace

from journey_fusion_report import live, matched_evidence, pair_index, read, replay, verify_inputs
from journey_region_report import RUBRIC
from composition import visual_feedback as fb, visual_report

# 对照原片和项目判据人工填写的演练反馈。不向项目库写入签名或修改原始结论。
FEEDBACK = (("6-6", "outfit"), ("8-8", "face"))


def people_evidence(root, previous, version, idx):
    groups, regions = [], []
    for _, kind, _, _, _, pair, anchor in matched_evidence(root, previous, version, idx):
        if kind == "character":
            groups.append(anchor)
            regions.append(pair)
    result = visual_report.combine(dict(errors=0, warnings=0, findings=[], metrics={}),
                                   dict(groups=groups, regions=regions, total=len(groups)))
    return result["visual"]


def _apply(visual, verdict):
    for key, code in FEEDBACK:
        region, = [s for s in visual["regions"] if s["key"] == key and code in s["items"]]
        task = SimpleNamespace(key=key, code=code, verdict=verdict, calibrate=verdict == "angle",
                               asset_id=region["subject"]["id"])
        visual = fb.record(visual, task, 0)
    return visual


def evaluate(root, previous, fusion, refs, output):
    start = time.monotonic()
    frames = verify_inputs(root, refs, output / "evidence")
    idx = pair_index(root)
    v1, v2 = [people_evidence(root, previous, version, idx) for version in (1, 2)]
    first, second = fb.queue(v1), fb.queue(v2)
    prior = _apply(v1, "angle")
    reviewed = fb.queue(prior)
    later = fb.queue(v2, prior, 1)
    assert fb.queue(v2, _apply(prior, "undo"), 1) == second
    assert fb.queue(v2, v1, 1) == second
    assert not any(row["feedback"] for row in later["items"])

    # 以下才读取人工分数。对照上一轮保存的整体结果，避免更改抽样或评分分母。
    saved = read(fusion / "scores.json")
    original = replay(root, previous)
    assert frames == saved["verified_frames"] and original == saved["replay"]
    props = live(fusion / "live", idx)
    assert props == saved["live"]
    people = []
    gold = read(RUBRIC)
    for version, before, after in [(1, first, reviewed), (2, second, later)]:
        for raw, row in zip(before["items"], after["items"], strict=True):
            key, _, code = fb.slot(row)
            assert fb.slot(raw) == fb.slot(row)
            manual = gold[str(version)][key][code]
            people.append(dict(version=version, key=key, code=code, manual=manual, baseline=raw["status"],
                               status=row["status"], source=row["source"], note=gold[str(version)][key]["note"]))
    known = [r for r in people if r["manual"] != "unclear"]
    assert len(people) == 16 and len(known) == 10
    assert all(r["status"] == r["baseline"] for r in people if r["manual"] == "unclear")
    assert all(r["status"] == "risk" for r in known if r["manual"] == "risk")
    assert not any(r["status"] == "risk" for r in known if r["manual"] == "clear")
    focus = [r for r in known if r["baseline"] == "pending"]
    counts = {status: sum(r["status"] == status for r in focus) for status in ("reviewed", "spot", "pending")}
    assert len(focus) == 5 and counts == dict(reviewed=2, spot=2, pending=1), focus
    assert all(r["manual"] == "clear" for r in focus)
    assert first["pending"]-reviewed["pending"] == second["pending"]-later["pending"] == 2
    # 道具沿用真实的全幅按需回执。前版授权存在时也必须逐条与原结果相同。
    for v, stamp in [(1, "before"), (2, "after")]:
        vis = read(fusion / "live" / f"fusion-{stamp}.json")["report"]["visual"]
        check = fb.queue(vis, prior if v == 2 else None, 1)
        assert check == fb.queue(vis)
        assert all(r["status"] == ("risk" if v == 1 else "clear") for r in check["items"])
    assert props["scores"]["adaptive"]["found"] == 3 and props["scores"]["adaptive"]["false_alarm"] == 0
    stats = [dict(version=v, before=x["pending"], after=y["pending"], reviewed=y["reviewed"], spot=y["spot"])
             for v, x, y in [(1, first, reviewed), (2, second, later)]]
    data = dict(feedback=FEEDBACK, known_pending=counts, all_people=stats, people=people, props=props["rows"],
                media={k: gold["inputs"][k] for k in ("review", "delivery")}, verified_frames=frames,
                historical_prop_ms=props["prop_ms"], replay_seconds=round(time.monotonic()-start, 3))
    (output / "scores.json").write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")
    print(counts, stats, "复验秒数", data["replay_seconds"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("regions", "previous", "fusion", "refs", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    evaluate(args.regions, args.previous, args.fusion, args.refs, args.output)
