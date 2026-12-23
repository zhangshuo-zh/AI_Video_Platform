"""Prepare pose-local SDXL jobs or verify and restore their local receipts. No networking."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from types import SimpleNamespace

from training_repair_grid import core, images, source
from training_prop_refine import verified_patch
from services.training_pkg import pose_fit, pose_locate, prop_refine, repair_evidence


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def prepare(fitted, spec, adapter):
    bounds = fitted.permission.getbbox()
    if not bounds or max(fitted.permission.crop(bounds).size) > min(fitted.draft.size):
        raise ValueError("允许区域过宽或为空，请分开处理")
    frame = core.context(fitted.draft.size, bounds)
    crop, mask = core.resize_inputs(
        fitted.draft.crop(frame), fitted.permission.crop(frame)
    )
    if not mask.getbbox():
        raise ValueError("缩放后没有可用的重绘范围")
    photo, matte = [images.image_digest(im) + ".png" for im in (crop, mask)]
    edit = SimpleNamespace(
        target="sword", prompt=spec.prompt, seed=spec.seeds[0], denoise=spec.denoise
    )
    return core.graph(edit, "noobai-xl", adapter, source=photo, mask=matte), {
        photo: crop,
        matte: mask,
    }


def run(manifest: Path, template: Path, dest: Path, adapter=None, results=None):
    if adapter and not re.fullmatch(r"[\w.-]+\.safetensors", adapter):
        raise ValueError("只接受已安装的 LoRA 文件名")
    spec = prop_refine.Recipe.model_validate_json(template.read_text(encoding="utf-8"))
    cases = json.loads(manifest.read_text(encoding="utf-8"))
    if (
        not isinstance(cases, list)
        or not 1 <= len(cases) <= 128
        or len(spec.seeds) != 1
    ):
        raise ValueError("需要 1 至 128 帧和一个固定种子")
    dest.mkdir(parents=True, exist_ok=False)
    if not results:
        (dest / "input").mkdir()
    summary, workflows = [], []
    for item in cases:
        key = item["key"]
        if (
            not re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", key)
            or (dest / key).exists()
            or key == "input"
        ):
            raise ValueError("帧编号重复或无效")
        folder = dest / key
        folder.mkdir()
        image = source(manifest.parent, item["source"], exact=True)
        # Optionally reuse the browser's two clicks. Recompute all geometry and masks.
        options = item
        if "record" in item:
            name = item["record"]
            if not re.fullmatch(r"[\w.-]+\.json", name) or any(
                k in item for k in ("side", "hip", "pose", "hints")
            ):
                raise ValueError("请提供同目录定位记录，不能同时覆盖定位参数")
            path = manifest.parent / name
            if path.is_symlink() or path.stat().st_size > 65536:
                raise ValueError("请提供独立的小型定位记录")
            options = json.loads(path.read_text(encoding="utf-8"))
        rec = pose_locate.locate(
            image,
            options["pose"],
            options["side"],
            options["hip"],
            options.get("hints"),
        )
        plan = pose_fit.regions(image, rec)
        pose_locate.overlay(image, rec, plan).save(folder / "overlay.png")
        rec.update(
            protected=plan.protected,
            targets=list(plan.targets),
            reason=plan.reason,
            status="review" if plan.permission.getbbox() else "abstain",
        )
        if "record" in item and any(options.get(k) != v for k, v in rec.items()):
            raise ValueError("定位记录已过期或与当前帧不符，请重新定位")
        save(folder / "locate.json", rec)
        entry = dict(key=key, **rec)
        summary.append(entry)
        if rec["status"] != "review":
            continue
        fitted = pose_fit.build(
            image, rec, spec, lambda name: source(template.parent, name)
        )
        fitted.permission.save(folder / "mask.png")
        fitted.draft.save(folder / "projection.png")
        graph, inputs = prepare(fitted, spec, adapter)
        case = dict(
            key=key, workflow=graph, recipe=fingerprint([spec.model_dump(), rec])
        )
        workflows.append(case)
        if not results:
            for name, im in inputs.items():
                im.save(dest / "input" / name)
            continue
        patch, digest = verified_patch(results, case)
        box = fitted.permission.getbbox()
        fixed = core.merge_mask(fitted.draft, box, fitted.permission.crop(box), patch)
        for label, img in [("diffused", fixed), ("restored", fitted.restore(fixed))]:
            check = repair_evidence.compare(image, img, fitted.permission)
            if check["status"] == "leak":
                raise ValueError("出现越界变化")
            img.save(folder / (label + ".png"))
            entry[label] = dict(patch=digest, **check)
    save(dest / "cases.json", workflows)
    save(dest / "review.json", summary)
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("manifest", "template", "dest"):
        cli.add_argument(field, type=Path)
    cli.add_argument("--adapter")
    cli.add_argument("--results", type=Path)
    records = run(**vars(cli.parse_args()))
    print(
        len(records),
        "frames",
        sum(row["status"] == "review" for row in records),
        "review",
    )
