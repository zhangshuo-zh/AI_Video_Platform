"""A reusable sword identity is a set of independently projected reference components."""

from __future__ import annotations
from typing import Literal, Annotated
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .prop_geometry import Points, Quad, Perspective

Component = Literal["hilt", "guard", "sheath", "pendant"]
LABELS = {"hilt": "剑柄", "guard": "剑格", "sheath": "剑鞘", "pendant": "挂饰"}


Percent = Annotated[int, Field(ge=0, le=100, strict=True)]


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: int = Field(gt=0, le=2**63 - 1, strict=True)
    version: int = Field(gt=0, le=2**31 - 1, strict=True)
    component: Component
    span: tuple[Percent, Percent] = (0, 100)

    @model_validator(mode="after")
    def ordered(self):
        if self.span[1] - self.span[0] < 15:
            raise ValueError("参考可见区间请按从上到下的顺序至少保留 15%")
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(min_length=3, max_length=512)
    corners: Quad
    outline: Points | None = None


def visible_corners(corners, span):
    a, b, c, d = corners

    def between(start, end, t):
        return tuple(round(x + (y - x) * t / 100) for x, y in zip(start, end, strict=True))

    top, bottom = span
    return [between(a, d, top), between(b, c, top), between(b, c, bottom), between(a, d, bottom)]


def placement(source: Source, target, component, span=(0, 100)):
    """The quad controls projection. A separate contour leaves holes around fine details."""
    if len(target) != 4:
        raise ValueError("请在待修图标出部件的四个对应角")
    frame = Perspective(source=visible_corners(source.corners, span), target=target)
    guide = dict(ref=source.ref, points=source.outline or source.corners, angle=0, lock=True)
    return dict(
        target="pendant" if component == "pendant" else "sword", guide=guide, perspective=frame
    )


VIEWS = {"guard": ("side",), "sheath": ("end", "reverse")}


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    proof: str = Field(pattern="^[0-9a-f]{64}$")
    component: Component
    name: str = Field(default="", max_length=40)
    template: int | None = Field(default=None, gt=0, le=2**63 - 1, strict=True)
    version: int | None = Field(default=None, gt=0, le=2**31 - 1, strict=True)
    action: Literal["save", "remove"] = "save"
    source: Source | None = None
    view: Literal["main", "side", "end", "reverse"] = "main"

    @model_validator(mode="after")
    def compatible(self):
        if self.view != "main" and (
            self.view not in VIEWS.get(self.component, ()) or not self.template or not self.version
        ):
            raise ValueError("附加视角需绑定已有的对应部件和模板版本")
        return self


def visible(catalog, row):
    refs = row["spec"].get("repair_refs", row["spec"]["sources"])
    result = []
    for entry in catalog:
        if entry["asset"] != row["asset_id"]:
            continue
        parts = {}
        views: dict = {}
        for key, item in entry["parts"].items():
            # Do not reveal even a filename that is now held out by the current batch.
            parts[key] = (
                item["source"] if refs.get(item["source"]["ref"]) == item["proof"] else None
            )
            for view, child in item.get("views", {}).items():
                if view not in VIEWS.get(key, ()):
                    continue
                src = child["source"]
                views.setdefault(key, {})[view] = (
                    src if parts[key] and refs.get(src["ref"]) == child["proof"] else None
                )
        result.append(dict(entry, parts=parts, views=views))
    return result


def resolve(catalog, row, binding):
    for entry in visible(catalog, row):
        if entry["id"] == binding.template and entry["version"] == binding.version:
            source = entry["parts"].get(binding.component)
            if source:
                return Source.model_validate(source)
            raise ValueError("部件缺失或参考不在本批可用原图中")
    raise ValueError("道具模板已变更或不可用，请刷新后重新选择")
