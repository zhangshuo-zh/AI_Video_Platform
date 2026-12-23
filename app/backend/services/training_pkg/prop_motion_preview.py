"""Ephemeral video previews for a pending, verified training candidate.

The numerical subprocess receives only local files, component geometry and tunings.
It has no knowledge of project ids, library paths, users, or job credentials.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
import shutil
import tempfile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

import media_upload
from prop_motion import landmark_runtime
from repositories import training_props
from . import prop_holder, prop_parts, prop_geometry, prop_sources, sample_fill, sample_review

MAX_UPLOAD = 32 * 1024**2
MAX_RESULT = 24 * 1024**2
MAX_FRAMES = 121
_SLOT = landmark_runtime.SLOT
Side = Annotated[int, Field(strict=True, ge=64, le=1280)]


class Mark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame: int = Field(strict=True, ge=0, lt=MAX_FRAMES)
    corners: prop_geometry.Quad


class Track(prop_parts.Binding):
    marks: list[Mark] = Field(max_length=12)


class Clip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    size: tuple[Side, Side]
    tracks: list[Track] = Field(min_length=1, max_length=4)
    auto: Literal["draw", "swing"] | None = None
    holder: str | None = Field(default=None, pattern="^[a-f0-9]{64}$", strict=True)
    sample_views: bool = Field(default=False, strict=True)
    smooth: float = Field(default=1.0, ge=0, le=1, strict=True)
    blend: float = Field(default=0.8, ge=0.1, le=1, strict=True)

    @model_validator(mode="after")
    def coherent(self):
        w, h = self.size
        if w * h > 921600 or w % 2 or h % 2:
            raise ValueError("请选择不超过 720p 的偶数尺寸视频")
        if (
            len({s.component for s in self.tracks}) != len(self.tracks)
            or len({(s.template, s.version) for s in self.tracks}) != 1
        ):
            raise ValueError("一次仅跟踪同一版模板，每个部件只登记一组")
        if self.holder and (not self.auto or self.sample_views):
            raise ValueError("持剑人绑定需使用标准库自动跟踪")
        if self.sample_views and not self.auto:
            raise ValueError("本片临时参考只能用于自动跟踪")
        if self.auto:
            keys = {p.component for p in self.tracks}
            required = {"guard", "sheath"} if self.auto == "draw" else {"guard"}
            if keys != required or any(p.marks or p.span != (0, 100) for p in self.tracks):
                raise ValueError("自动拔剑需完整剑格和剑鞘，挥剑仅需剑格，请勿混用手动标记")
        elif any(not p.marks for p in self.tracks):
            raise ValueError("手动跟踪需要逐部件提供关键帧")
        for part in self.tracks:
            indices = [m.frame for m in part.marks]
            if sorted(set(indices)) != indices:
                raise ValueError("关键帧须按时间排列且不能重复")
            for m in part.marks:
                prop_geometry.validate_quad(m.corners, self.size)
                xs, ys = zip(*m.corners, strict=True)
                if (max(xs) - min(xs)) * (max(ys) - min(ys)) > w * h * 0.5:
                    raise ValueError("一次只标记局部部件")
        return self


def _plan(project, key, spec, folder=None):
    if spec.holder:
        raise ValueError("请在道具标准库中启用持剑人绑定")
    row = sample_review.pending(project, key)
    sample_review.verified(project, row, spec.proof)
    catalog = training_props.catalog(project, row["asset_id"])
    refs: dict = {}
    tracks = []
    available = {entry["id"]: entry for entry in prop_parts.visible(catalog, row)}

    def image_for(src, stem):
        if src.ref not in refs:
            refs[src.ref] = prop_sources.read(project, row, src.ref)
        image = refs[src.ref]
        if folder is not None:
            image.save(folder / (stem + ".png"))
        return image

    for track in spec.tracks:
        src = prop_parts.resolve(catalog, row, track)
        image = image_for(src, track.component)
        variants = {}
        # Resolve from the currently authorized references, never client filenames.
        if spec.auto:
            for view, data in available[track.template]["views"].get(track.component, {}).items():
                if not data:
                    continue
                alt = prop_parts.Source.model_validate(data)
                alt_image = image_for(alt, track.component + "-" + view)
                prop_geometry.validate_quad(alt.corners, alt_image.size)
                variants[view] = dict(corners=alt.corners, outline=alt.outline or alt.corners)
        visible = prop_parts.visible_corners(src.corners, track.span)
        prop_geometry.validate_quad(visible, image.size)
        tracks.append(
            dict(
                component=track.component,
                span=track.span,
                views=variants,
                source=dict(corners=visible, outline=src.outline or src.corners),
                marks=[m.model_dump() for m in track.marks],
            )
        )
    return dict(
        size=spec.size,
        tracks=tracks,
        blend=spec.blend,
        smooth=spec.smooth,
        auto=spec.auto,
        sample_views=spec.sample_views,
    )


def _run(folder):
    landmark_runtime.run(folder, [("codec", ["decode"]), ("engine", []), ("codec", ["encode"])])


def _check_views(report, keys, size, expected, temporary):
    registered = report["auto"].get("views")
    if (
        not isinstance(registered, dict)
        or set(registered) != set(keys)
        or (expected is not None and registered != expected)
    ):
        raise ValueError("多视角回执与登记不符")
    cuts = set(report["auto"]["cuts"])
    w, h = size
    samples = set()
    for c in report["auto"].get("candidates", []):
        component = c["component"]
        frame = c["frame"]
        if (
            component not in keys
            or c["view"] not in prop_parts.VIEWS.get(component, ())
            or not 0 <= frame < report["video"]["count"]
            or c["view"] in registered[component]
        ):
            raise ValueError("临时参考与部件不符")
        seed = report["tracks"][component]["rows"][frame]
        if (
            seed.get("view") != c["view"]
            or seed.get("corners") != c["corners"]
            or not seed.get("observation")
        ):
            raise ValueError("临时参考缺少原片观测")
        if c["applied"]:
            if not temporary or seed.get("reference") != "observe":
                raise ValueError("未启用本片临时参考或改写了样本帧")
            samples.add((component, c["view"], frame))
    for key, track in report["tracks"].items():
        if any(v not in prop_parts.VIEWS.get(key, ()) for v in registered[key]):
            raise ValueError("视角与部件不符")
        rows = track["rows"]
        for i, row in enumerate(rows):
            state = row.get("state")
            source = row.get("reference", "main")
            view = row.get("view", "main")
            if "sample" in row or source == "sample":
                donor = row.get("sample")
                if (
                    (key, view, donor) not in samples
                    or source not in ("sample", "observe")
                    or not row.get("observation")
                    or any(min(i, donor) < cut <= max(i, donor) for cut in cuts)
                ):
                    raise ValueError("临时参考不得跨镜头或跨部件")
            if (
                source not in ("main", "observe", "sample")
                and (source != view or source not in registered[key])
            ) or (source == "observe" and row["painted"]):
                raise ValueError("不得使用未登记或仅观察的视角贴图")
            if state not in ("turned", "reidentified"):
                if row.get("observation") or view not in (
                    ("main", "side") if key == "guard" else ("main",)
                ):
                    raise ValueError("多视角证据状态异常")
                continue
            evidence = row.get("observation") or {}
            point = evidence.get("point", [])
            if (
                len(point) != 2
                or not (0 <= point[0] < w and 0 <= point[1] < h)
                or not 0 < evidence.get("grip", 0) <= 1
                or not 0 < evidence.get("metal", 0) <= 1
                or not row.get("corners")
                or row.get("raw") is not None
            ):
                raise ValueError("重识别证据不完整")
            if state == "turned":
                if (
                    key != "sheath"
                    or view not in ("end", "reverse")
                    or source == "main"
                    or i < 3
                    or i in cuts
                    or rows[i - 1].get("state") not in ("independent", "turned", "occluded")
                ):
                    raise ValueError("翻转缺少连续鞘口证据")
            elif (
                key != "guard"
                or view != "side"
                or not any(
                    0 <= j
                    and j + 2 < len(rows)
                    and j + 1 not in cuts
                    and j + 2 not in cuts
                    and all(r.get("state") == state for r in rows[j : j + 3])
                    for j in range(i - 2, i + 1)
                )
            ):
                raise ValueError("剑格重识别需同镜头连续三帧")


def _check_motion(report, count, mode):
    """Reject incompatible evidence before exposing the frame shortcuts or downloads."""
    raster = report["video"].get("raster") or {}
    profile = raster.get("profile") or []
    hashes = raster.get("frames") or []
    if (
        len(profile) != 4
        or profile[-1] not in ("planar8-q14-v1", "native-rgb")
        or len(hashes) != count
        or not all(
            isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h)
            for h in [raster.get("sha256"), *hashes]
        )
    ):
        raise ValueError("解码版本或逐帧摘要不完整")
    auto = report["auto"]
    cuts = auto.get("cuts") or []
    if not cuts or cuts[0] != 0 or cuts != sorted(set(cuts)) or cuts[-1] >= count:
        raise ValueError("跟踪分段无效")
    if any(len(auto.get(k, [])) != count for k in ("tones", "support")):
        raise ValueError("跟踪帧数与纹样校正不同步")
    links = auto.get("links", [])
    if len(links) != (count if mode == "swing" else 0) or any(
        link and (i + 1 in cuts or i + 1 >= count) for i, link in enumerate(links)
    ):
        raise ValueError("纹样对齐不能跨分段")
    for key, track in report["tracks"].items():
        rows = track["rows"]
        for i, row in enumerate(rows):
            if "opacity" in row and (
                row.get("state") != "independent" or row["opacity"] not in (0.25, 0.5, 0.75)
            ):
                raise ValueError("独立鞘口渐隐参数无效")
            if row.get("state") == "independent":
                if (
                    mode != "draw"
                    or key != "sheath"
                    or i < 2
                    or i in cuts
                    or i - 1 in cuts
                    or row.get("raw") is not None
                    or not row.get("corners")
                    or not rows[i - 1].get("corners")
                    or not rows[i - 2].get("corners")
                ):
                    raise ValueError("独立鞘口没有连续依据")
    for i, stat in enumerate(report["frames"]):
        n = stat.get("stabilized", 0)
        if n and (
            mode != "swing"
            or not 0 < n <= stat["painted"]
            or not (links[i] or (i > 0 and links[i - 1]))
        ):
            raise ValueError("纹样稳定缺少相邻可见证据")


def _check_ownership(report):
    """A disputed identity locks the entire repair, including interpolated poses and seams."""
    auto = report["auto"]
    owners = auto.get("ownership", [])
    n = len(report["frames"])
    cuts = set(auto["cuts"])

    def triple(i, check):
        return any(
            0 <= j
            and j + 2 < n
            and j + 1 not in cuts
            and j + 2 not in cuts
            and all(check(k) for k in range(j, j + 3))
            for j in range(i - 2, i + 1)
        )

    if len(owners) != n:
        raise ValueError("身份核验帧数不符")
    for i, kind in enumerate(owners):
        if kind not in {
            "matched",
            "single",
            "returned",
            "ambiguous",
            "unresolved",
            "overlap",
            "unverified",
        }:
            raise ValueError("未知身份状态")
        if kind in {"matched", "returned"} and not triple(i, lambda k: owners[k] == kind):
            raise ValueError("身份确认必须连续三帧")
        if kind not in {"matched", "single", "returned"} and (
            report["frames"][i]["changed"]
            or report["frames"][i]["painted"]
            or auto["seams"][i]
            or any(t["rows"][i]["painted"] for t in report["tracks"].values())
        ):
            raise ValueError("归属冲突期间必须保留原画")
        for key, t in report["tracks"].items():
            row = t["rows"][i]
            if row["state"] == "resumed":
                if (
                    key != "sheath"
                    or auto["mode"] != "draw"
                    or row["raw"] is not None
                    or not row["corners"]
                    or not triple(i, lambda k: t["rows"][k]["state"] == "resumed")
                ):
                    raise ValueError("缺少鞘口重新识别依据")
            if "texture" in row:
                v = row["texture"]
                if (
                    not row["painted"]
                    or not 0 <= v["retain"] <= 1
                    or not all(0 <= v[k] <= 255 for k in ["source", "reference"])
                ):
                    raise ValueError("自适应纹样回执不符合范围")


def _result(folder, digest, spec, views=None):
    report = json.loads((folder / "report.json").read_text())
    video = report["video"]
    count = video["count"]
    parts = report["tracks"]
    if (
        video["sha256"] != digest
        or (video["width"], video["height"]) != spec.size
        or not 2 <= count <= MAX_FRAMES
        or count != len(report["frames"])
        or set(parts) != {t.component for t in spec.tracks}
        or any(len(t["rows"]) != count for t in parts.values())
        or any(r["outside"] for r in report["frames"])
    ):
        raise ValueError("未通过跟踪帧数或保护区检查")
    if spec.auto:
        details = report.get("auto") or {}
        if (
            report.get("engine") != ("flow-10" if spec.holder else "flow-9")
            or details.get("mode") != spec.auto
            or any(len(details.get(k, [])) != count for k in ("mounts", "seams"))
            or any(t.get("marks") for t in parts.values())
            or any(
                r["painted"]
                and (
                    r["state"]
                    not in ("ok", "recovered", "independent", "reidentified", "turned", "resumed")
                    or not r["corners"]
                )
                for t in parts.values()
                for r in t["rows"]
            )
            or any(
                g and (spec.auto != "draw" or not 0 <= g["after"] <= g["before"])
                for g in details["seams"]
            )
        ):
            raise ValueError("自动跟踪证据不完整或与请求不符")
        _check_motion(report, count, spec.auto)
        _check_views(report, parts, spec.size, views, spec.sample_views)
        _check_ownership(report)
        prop_holder.validate(report, spec.size, bool(spec.holder))
        w, h = spec.size
        for row in details["mounts"]:
            point = row["point"]
            if (row["state"] in ("seen", "recovered")) != bool(point) or (
                point and not (0 <= point[0] < w and 0 <= point[1] < h)
            ):
                raise ValueError("挂点落在画外或遮挡期间错误补点")
    videos = {}
    report["request"] = spec.model_dump(mode="json")
    report["sha256"] = {}
    for name in ("review", "fixed"):
        path = folder / (name + ".mp4")
        if not 0 < path.stat().st_size <= MAX_RESULT:
            raise ValueError("输出过大或为空，请缩短视频")
        blob = path.read_bytes()
        if blob[4:8] != b"ftyp":
            raise ValueError("无效的预览视频")
        report["sha256"][name] = hashlib.sha256(blob).hexdigest()
        videos[name] = base64.b64encode(blob).decode("ascii")
    return dict(report=report, **videos)


def preview(project, key, actor, payload, upload, planner=None):
    planner = planner or _plan
    try:
        spec = Clip.model_validate_json(payload)
    except ValueError as exc:
        raise ValueError("请核对视频尺寸、部件版本和关键帧四角") from exc
    if not _SLOT.acquire(blocking=False):
        raise ValueError("已有短片正在处理，请稍后重试")
    try:
        with tempfile.TemporaryDirectory(prefix="fv-prop-motion-") as root:
            folder = Path(root)
            if shutil.disk_usage(folder).free < 900 * 1024**2:
                raise ValueError("临时目录至少需要 900 MiB 可用空间")
            digest = media_upload.save_upload(
                upload, folder / "input.mp4", MAX_UPLOAD, "短片应在 32 MiB 以内"
            )
            plan = planner(project, key, spec, folder)
            (folder / "plan.json").write_text(json.dumps(plan))
            _run(folder)
            sample_fill.authorize(project, actor)
            if planner(project, key, spec) != plan:
                raise ValueError("模板已变化，需重新预览")
            views = {part["component"]: sorted(part["views"]) for part in plan["tracks"]}
            result = _result(folder, digest, spec, views)
            if "atlas" in plan:
                result["report"]["atlas"] = plan["atlas"]
            return result
    finally:
        _SLOT.release()
