"""Prepare masked SDXL controls, or replay their receipts without loading a model."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from training_repair_grid import core, images, source
from services.training_pkg import prop_refine, repair_evidence


def cases(manifest, adapter):
    if adapter and not re.fullmatch(r"[\w.-]+\.safetensors", adapter):
        raise ValueError("只接受已安装的 LoRA 文件名")
    spec = prop_refine.Recipe.model_validate_json(manifest.read_text(encoding="utf-8"))
    original = source(manifest.parent, spec.original)
    fitted = prop_refine.fit(original, spec, lambda name: source(manifest.parent, name))
    return spec, original, fitted


def plans(spec, original, fitted, adapter):
    # Keep the initial recipe digest stable when both high-detail options are absent.
    default_fit = not spec.fine and not any(part.finish_only for part in spec.layers)
    skipped = {"fine": True, "layers": {"__all__": {"finish_only"}}} if default_fit else {}
    recipe = hashlib.sha256(spec.model_dump_json(exclude=skipped).encode()).hexdigest()
    for mode, base in (("plain", original), ("fitted", fitted.draft)):
        for seed in spec.seeds:
            edit = spec.edit(base, seed)
            crop, matte = core.prepare(base, edit)
            photo, mask = [images.image_digest(im) + ".png" for im in (crop, matte)]
            inputs = {photo: crop, mask: matte}
            graph = core.graph(edit, "noobai-xl", adapter, source=photo, mask=mask)
            yield dict(key=f"{mode}-{seed}", workflow=graph,
                       recipe=recipe), inputs, edit, base


def verified_patch(results, case):
    key = case["key"]
    receipt = json.loads((results / (key + ".json")).read_text(encoding="utf-8"))
    name = key + ".png"
    if any(receipt.get(k) != v for k, v in case.items()):
        raise ValueError("回执与重建的工作流不符")
    patch = source(results, name)
    digest = hashlib.sha256((results / name).read_bytes()).hexdigest()
    if receipt.get("sha256") != digest:
        raise ValueError("局部输出与回执摘要不符")
    return patch, digest


def run(manifest: Path, dest: Path, adapter=None, results=None):
    spec, original, fitted = cases(manifest, adapter)
    dest.mkdir(exist_ok=False, parents=True)
    rows = []
    if not results:
        (dest / "input").mkdir()
    original.save(dest / "before.png")
    fitted.permission.save(dest / "mask.png")
    fitted.draft.save(dest / "projection.png")
    for case, inputs, edit, base in plans(spec, original, fitted, adapter):
        if not results:
            for name, im in inputs.items():
                path = dest / "input" / name
                if not path.exists():
                    im.save(path)
            rows.append(case)
            continue
        key = case["key"]
        patch, digest = verified_patch(results, case)
        fixed = core.merge(base, edit, patch)
        variants = {key: fixed}
        if key.startswith("fitted-"):
            variants[f"locked-{edit.seed}"] = fitted.restore(fixed)
        for label, candidate in variants.items():
            report = repair_evidence.compare(original, candidate, fitted.permission)
            if report["status"] == "leak":
                raise ValueError("选区外出现变化")
            candidate.save(dest / (label + ".png"))
            rows.append(dict(key=label, receipt=key, patch=digest, **report))
    path = dest / ("verification.json" if results else "cases.json")
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--adapter")
    parser.add_argument("--results", type=Path, help="Directory with paired PNGs and SHA-256 receipts")
    args = parser.parse_args()
    print(len(run(**vars(args))), "verified variants" if args.results else "workflows")
