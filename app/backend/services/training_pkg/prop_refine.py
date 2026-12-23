"""Fit independent accessory parts under one immutable edit and occlusion mask."""
from dataclasses import dataclass
from typing import Annotated

from PIL import Image, ImageChops, ImageDraw
from pydantic import BaseModel, ConfigDict, Field

from . import prop_geometry as geo, prop_parts, repair_core as core, training_images as images


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: prop_parts.Component
    source: prop_parts.Source
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    target: geo.Quad
    finish_only: bool = Field(default=False, strict=True)
    holes: list[geo.Points] = Field(default_factory=list, max_length=12)


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original: str
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    points: geo.Points
    preserve: list[geo.Points] = Field(default_factory=list, max_length=6)
    layers: list[Layer] = Field(min_length=1, max_length=12)
    fine: bool = Field(default=False, strict=True)
    prompt: str = Field(min_length=1, max_length=512)
    denoise: float = Field(ge=.12, le=.85, strict=True)
    seeds: list[Annotated[int, Field(ge=0, le=2**31-1, strict=True)]] = Field(min_length=1, max_length=12)

    def edit(self, image, seed):
        return core.Edit(proof=images.image_digest(image), target="sword", points=self.points,
                         preserve=self.preserve, prompt=self.prompt, seed=seed, denoise=self.denoise)


@dataclass
class Fitted:
    draft: Image.Image
    permission: Image.Image
    coverage: Image.Image
    finish: Image.Image | None = None

    def restore(self, result):
        """Restore fine metalwork even when the connector is narrower than a latent cell."""
        if result.size != self.draft.size or result.mode != "RGB":
            raise ValueError("重绘结果和原图不匹配")
        # Full coverage restores the original projected pixels. Antialiased edges admit some diffusion.
        inside = Image.composite(self.draft, result, self.coverage)
        if self.finish is not None:
            inside.paste(self.finish, (0, 0), self.finish)
        return Image.composite(inside, self.draft, self.permission)


def _piece(reference, layer, bounds, size, fine):
    part = layer.source
    rect, matte = core.selection(reference.size, part.outline or part.corners, local=False)
    draw = ImageDraw.Draw(matte)
    for hole in layer.holes:
        if len(hole) < 3 or any(not (rect[0] <= x < rect[2] and rect[1] <= y < rect[3]) for x, y in hole):
            raise ValueError("镂空轮廓需在参考部件内，至少三点")
        draw.polygon([(x-rect[0], y-rect[1]) for x, y in hole], fill=0)
    piece = reference.crop(rect).convert("RGBA")
    piece.putalpha(matte)
    frame = geo.Perspective(source=part.corners, target=layer.target)
    return geo.project(piece, frame, rect, bounds, reference.size, size, antialias=True, fine=fine)


def fit(original, recipe: Recipe, load_reference) -> Fitted:
    """Project back-to-front. Both the colour and detail lock must respect foreground holes."""
    if original.mode != "RGB" or images.image_digest(original) != recipe.proof:
        raise ValueError("待修图与精修计划不一致")
    if len(set(recipe.seeds)) != len(recipe.seeds):
        raise ValueError("种子不能重复")
    edit = recipe.edit(original, recipe.seeds[0])
    bounds, allowed, _ = core.region(original.size, edit, original)
    return render(original, bounds, allowed, recipe.layers, load_reference, fine=recipe.fine)


def render(original, bounds, allowed, layers, load_reference, *, fine, clips=None) -> Fitted:
    """Render checked sources in a shared ROI, optionally clipping each part to its own island."""
    permission = Image.new("L", original.size)
    permission.paste(allowed, bounds[:2])
    projected = Image.new("RGBA", allowed.size)
    finish = None
    previous = None
    for layer in layers:
        if previous != layer.source.ref:
            previous = layer.source.ref
            reference = load_reference(previous)
            digest = images.image_digest(reference)
        if digest != layer.proof:
            raise ValueError("参考图内容与精修计划不一致")
        piece = _piece(reference, layer, bounds, original.size, fine)
        alpha = ImageChops.multiply(piece.getchannel("A"), allowed)
        if clips is not None:
            alpha = ImageChops.multiply(alpha, clips[layer.component])
        if not sum(alpha.histogram()[128:]):
            raise ValueError("部件未落入允许修改的范围")
        piece.putalpha(alpha)
        if layer.finish_only:
            # Local-only fittings never enter the exported model inputs.
            if finish is None:
                finish = Image.new("RGBA", original.size)
            finish.alpha_composite(piece, dest=bounds[:2])
        else:
            if finish is not None:
                raise ValueError("仅回贴部件须排在重绘部件之后")
            projected.alpha_composite(piece)
    if not projected.getbbox():
        raise ValueError("至少需要一个重绘部件")
    draft = original.copy()
    draft.paste(projected, bounds[:2], projected)
    coverage = Image.new("L", original.size)
    coverage.paste(projected.getchannel("A"), bounds[:2])
    return Fitted(draft, permission, coverage, finish)
