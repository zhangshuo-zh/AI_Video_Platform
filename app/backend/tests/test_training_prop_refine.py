"""Projection, occlusion, cloud replay and provenance without a real model."""
import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image, ImageChops
from pydantic import ValidationError

from services.training_pkg import prop_refine, repair_evidence, training_images as images


@pytest.fixture
def parts():
    original = Image.new("RGB", (300, 360), "black")
    reference = Image.new("RGB", (300, 300), "red")
    reference.paste("blue", (100, 100, 150, 150))
    proof = images.image_digest(reference)
    square = [(10, 10), (59, 10), (59, 59), (10, 59)]
    offset = [(x + 90, y + 90) for x, y in square]
    data = dict(original="original.png", proof=images.image_digest(original), denoise=.36,
                prompt="belt clasp", seeds=[2220], points=[(90, 95), (165, 200)],
                preserve=[[(109, 103), (117, 165)]], layers=[
                    dict(component="guard", source=dict(ref="ref.png", corners=square),
                         target=offset, proof=proof, holes=[[(31, 29), (40, 29), (39, 39), (31, 39)]]),
                    dict(component="pendant", source=dict(ref="ref.png", corners=offset),
                         target=[(x, y + 35) for x, y in offset], proof=proof)])
    return original, reference, prop_refine.Recipe.model_validate(data)


def test_lock_preserves_holes_and_foreground(parts):
    before, ref, spec = parts
    fit = prop_refine.fit(before, spec, lambda _: ref)
    for image in (fit.draft, fit.restore(Image.new("RGB", before.size, "green"))):
        assert image.getpixel((105, 119)) == (255, 0, 0)
        assert image.getpixel((105, 142)) == (0, 0, 255)
        assert image.getpixel((112, 138)) == (0, 0, 0)
        assert repair_evidence.compare(before, image, fit.permission)["outside_changed"] == 0
    assert fit.coverage.getpixel((125, 125)) == 0
    assert fit.permission.getpixel((125, 125)) == 255
    assert fit.permission.getpixel((112, 125)) == 0


def test_wrong_source_and_overlapping_seeds(parts):
    before, ref, spec = parts
    with pytest.raises(ValueError, match="待修"):
        prop_refine.fit(ref, spec, lambda _: ref)
    spec.layers[-1].proof = spec.proof
    with pytest.raises(ValueError, match="参考"):
        prop_refine.fit(before, spec, lambda _: ref)
    spec.seeds *= 2
    with pytest.raises(ValueError, match="重复"):
        prop_refine.fit(before, spec, lambda _: ref)
    with pytest.raises(ValidationError):
        prop_refine.Recipe.model_validate({**spec.model_dump(), "seeds": [False]})


def test_invalid_ring_and_off_target(parts):
    before, ref, spec = parts
    layer = spec.layers[0]
    layer.holes[0][0] = (999, 999)
    with pytest.raises(ValueError, match="镂空"):
        prop_refine.fit(before, spec, lambda _: ref)
    layer.holes = []
    layer.target = layer.source.corners
    with pytest.raises(ValueError, match="未落"):
        prop_refine.fit(before, spec, lambda _: ref)


def test_cloud_refine_replay(parts, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools"))
    from training_prop_refine import run
    original, reference, spec = parts
    original.save(tmp_path / spec.original)
    reference.save(tmp_path / "ref.png")
    recipe = tmp_path / "recipe.json"
    recipe.write_text(spec.model_dump_json())
    with pytest.raises(ValueError, match="LoRA"):
        run(recipe, tmp_path / "plan", "../test.safetensors")
    plan = run(recipe, tmp_path / "plan", "test.safetensors")
    assert len(plan) == 2 and plan[0]["workflow"]["2"]["inputs"]["strength_model"] == .8
    assert len(list((tmp_path / "plan/input").iterdir())) == 3
    for case in plan:
        patch = tmp_path / (case["key"] + ".png")
        Image.new("RGB", (640, 640), "white").save(patch)
        digest = hashlib.sha256(patch.read_bytes()).hexdigest()
        patch.with_suffix(".json").write_text(json.dumps(dict(case, sha256=digest)))
    output = tmp_path / "output"
    rows = run(recipe, output, "test.safetensors", tmp_path)
    assert [r["key"] for r in rows] == ["plain-2220", "fitted-2220", "locked-2220"]
    assert all(r["status"] == "review" for r in rows)
    with Image.open(output / "locked-2220.png") as fixed:
        assert fixed.getpixel((105, 119)) == (255, 0, 0)
        assert fixed.getpixel((112, 138)) == (0, 0, 0)
        assert ImageChops.difference(fixed, original).getbbox()
    with pytest.raises(ValueError, match="工作流"):
        run(recipe, tmp_path / "different", "other.safetensors", tmp_path)
    Image.new("RGB", (640, 640), "red").save(tmp_path / "plain-2220.png")
    with pytest.raises(ValueError, match="摘要"):
        run(recipe, tmp_path / "corrupt", "test.safetensors", tmp_path)


def test_fine_finish_does_not_enter_inference(parts):
    original, reference, recipe = parts
    recipe.fine = True
    recipe.layers[-1].finish_only = True
    candidate = prop_refine.fit(original, recipe, lambda _: reference)
    assert candidate.draft.getpixel((105, 142)) == (255, 0, 0)
    assert candidate.restore(candidate.draft).getpixel((105, 142)) == (0, 0, 255)
    assert candidate.restore(candidate.draft).getpixel((112, 142)) == (0, 0, 0)
    recipe.layers.reverse()
    with pytest.raises(ValueError, match="回贴"):
        prop_refine.fit(original, recipe, lambda _: reference)
