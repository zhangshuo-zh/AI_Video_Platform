"""用隔离本机 Qwen3-VL 回放真实选帧与预登记的反例。无 --run 时不访问模型。"""
import argparse
import base64
import hashlib
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from journey_fusion_report import pair_index, read, _plan
from journey_region_report import SPEC
from composition import visual_inference as four, visual_regions as region, visual_fusion as fusion
from composition.encoding import snapshot_digest
from composition.visual_frames import extract_frame
from composition.visual_plan import subject_ids
from services import vision_ollama
from services.asset_vision_images import _encode

SPEC_CASES = SPEC.with_name("雨夜旧码头-策略评估判据.json")
MODEL = "qwen3-vl:4b"
WEIGHT = "a1b29c246319cdcb1f3842f36d29f198f737c0cf516ba1bcba34b1b974e87980"


def _frame(root, out, src, index, box, deadline):
    if len(src) == 3:
        return extract_frame(root/"fusion-quality-20261217"/"live"/(src[0]+".mp4"), src[index], deadline, box)
    image = (out if src[0] in ("coat.png", "clasp.png") else root/"岑听澜")/src[0]
    x, y, w, h = box
    # 静态对照沿用成片千分比取景及最长边限制。
    filters = (f"crop=trunc(iw*{w}/1000)-trunc(iw*{x}/1000):trunc(ih*{h}/1000)-trunc(ih*{y}/1000):"
               f"trunc(iw*{x}/1000):trunc(ih*{y}/1000):exact=1,"
               "scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2")
    raw = subprocess.check_output(["ffmpeg", "-loglevel", "error", "-nostdin", "-i", str(image), "-vf", filters,
                                   "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1"],
                                  timeout=15)
    return base64.b64encode(raw).decode()


def _inputs(root, out, case, mode, deadline):
    img = case["reference"]
    raw = ((root/"rain-repair-20261216" if img.startswith("refs/") else root/"岑听澜") / img).read_bytes()
    refs = [dict(case["ref"], image=_encode(raw, 640))]
    assert refs[0]["sha256"] == hashlib.sha256(raw).hexdigest()
    group = case["group"]
    if mode == "four":
        frames = [_frame(root, out, case[s], i, fusion.FULL, deadline) for s in fusion.SIDES for i in (1, 2)]
        schema = four._schema(group["checks"], refs)
        prompt = four._instruction(group) + four._reference_instruction(refs)

        def decode(answer):
            items = four.parse(answer, group["checks"], refs)
            four.verify_evidence(items, group)
            four._verify_references(items, refs)
            return dict(items=items, subject_ids=subject_ids(group))
    else:
        boxes = case["boxes"] if mode == "crop" else [fusion.FULL, fusion.FULL]
        subject = group["targets"][0]
        windows = {s: {"box": boxes[n], "frame": n+2} for n, s in enumerate(fusion.SIDES)}
        roi = region.Region(asset_id=subject["id"], **windows)
        frames = [_frame(root, out, case[s], 2-i, boxes[i], deadline) for i, s in enumerate(fusion.SIDES)]
        schema = region._schema(group["checks"], True)
        prompt = region._instruction(subject, refs)

        def decode(answer):
            return dict(items=region._parse(answer, schema, roi), subject=subject, region=roi.model_dump())
    return frames+[refs[0]["image"]], prompt, schema, decode


def cases(root, out):
    for number, row in enumerate(read(SPEC_CASES)["cases"], 1):
        prop = row["code"] == "prop"
        kind = "prop" if prop else "character"
        name = row["subject"]
        target = dict(id=number, kind=kind, name=name)
        group = dict(key="1-2", shots=[1, 2], times_ms=[0, 500, 1000, 1500], kind="cut", targets=[target],
                     people=[] if prop else [name], props=[name] if prop else [],
                     checks=["prop"] if prop else ["face", "outfit"])
        ref = row["reference"]
        img = (root/"rain-repair-20261216" if ref.startswith("refs/") else root/"岑听澜")/ref
        sha = hashlib.sha256(img.read_bytes()).hexdigest()
        reference = dict(kind=kind, key=sha, asset_id=number, name=name, variant=None, variant_id=None, sha256=sha,
                         purpose="材质细节" if prop else "封面定妆")
        yield dict(row, group=group, ref=reference), ("full", "crop", "four")
    # 组级四帧用于核查证据覆盖。是否能归到某个对象仍由生产融合规则决定。
    idx = pair_index(root/"region-quality-20261217")
    for v, media, stamp in [(1, "review", "before"), (2, "delivery", "after")]:
        original = idx[v, "10-10", "prop", "full"]
        t = original["times_ms"]
        folder = root/"fusion-quality-20261217"/"live"
        report = read(folder/f"fusion-{stamp}.json")
        plan = _plan(folder, v, report["report"]["metrics"], report["sha256"])["10-10"]
        assert plan["times_ms"] == t and plan["checks"] == ["prop", "motion"]
        yield dict(name=f"detail-{v}", group=plan, ref=original["references"][0], reference="refs/10.png",
                   left=[media, *t[:2]], right=[media, *t[2:]]), ("four",)


def run_case(root, out, case, mode, port, run):
    start = time.monotonic()
    images, prompt, schema, decode = _inputs(root, out, case, mode, start+130)
    stem = case["name"]+"-"+mode
    frames = [base64.b64decode(i) for i in images]
    endpoint = f"http://127.0.0.1:{port}"
    model_key = hashlib.sha256(f"{endpoint}\n{MODEL}\n{WEIGHT}".encode()).hexdigest()
    digest = snapshot_digest(dict(inputs=[hashlib.sha256(b).hexdigest() for b in frames],
                                  model_key=model_key, schema=schema, prompt=prompt, group=case["group"]))
    receipt = out/(stem+".json")
    saved = read(receipt) if receipt.exists() else None
    if saved is not None and saved["digest"] != digest:
        raise ValueError(f"{stem} 已有回执与本轮输入不符，请使用独立输出目录")
    for i, frame in enumerate(frames):
        (out/"evidence"/f"{stem}-{i+1}.jpg").write_bytes(frame)
    if saved is not None:
        return saved["result"]
    if not run:
        print(stem, "尚未推理", flush=True)
        return None
    answer = vision_ollama.ollama_vision_chat(endpoint, MODEL, images, prompt, start+130, schema=schema)
    elapsed = round((time.monotonic()-start)*1000)
    group = case["group"]
    result = {k: group[k] for k in ("key", "kind", "shots", "times_ms")}
    result.update(model=MODEL, model_key=model_key, references=[case["ref"]], elapsed_ms=elapsed,
                  checked_at=datetime.now().isoformat(timespec="seconds"), **decode(answer))
    receipt.write_text(json.dumps(dict(result=result, digest=digest), ensure_ascii=False, indent=2))
    print(stem, {k: i["state"] for k, i in result["items"].items()}, elapsed, flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--port", type=int, default=11693)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    (args.out/"evidence").mkdir(exist_ok=True, parents=True)
    if args.run:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{args.port}/api/tags", timeout=8) as f:
            assert any(x["name"] == MODEL and x["digest"] == WEIGHT for x in json.load(f)["models"])
    for case, modes in sorted(cases(args.root, args.out), key=lambda pair: len(pair[1])):
        for mode in modes:
            run_case(args.root, args.out, case, mode, args.port, args.run)


if __name__ == "__main__":
    main()
