"""Ephemeral video previews for a pending, verified training candidate.

The numerical subprocess receives only local files, component geometry and tunings.
It has no knowledge of project ids, library paths, users, or job credentials.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import BoundedSemaphore
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

import media_upload
import runtime
from repositories import training_props
from . import prop_parts, prop_geometry, prop_sources, sample_fill, sample_review

MAX_UPLOAD = 32 * 1024**2
MAX_RESULT = 24 * 1024**2
MAX_FRAMES = 121
ROOT = Path(__file__).resolve().parents[2]
_SLOT = BoundedSemaphore(1)
Side = Annotated[int, Field(strict=True, ge=64, le=1280)]


class Mark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame: int = Field(strict=True, ge=0, lt=MAX_FRAMES)
    corners: prop_geometry.Quad


class Track(prop_parts.Binding):
    marks: list[Mark] = Field(min_length=1, max_length=12)


class Clip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    size: tuple[Side, Side]
    tracks: list[Track] = Field(min_length=1, max_length=4)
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
    row = sample_review.pending(project, key)
    sample_review.verified(project, row, spec.proof)
    catalog = training_props.catalog(project, row["asset_id"])
    refs: dict = {}
    tracks = []
    for track in spec.tracks:
        src = prop_parts.resolve(catalog, row, track)
        if src.ref not in refs:
            refs[src.ref] = prop_sources.read(project, row, src.ref)
        image = refs[src.ref]
        if folder is not None:
            image.save(folder / (track.component + ".png"))
        visible = prop_parts.visible_corners(src.corners, track.span)
        prop_geometry.validate_quad(visible, image.size)
        tracks.append(
            dict(
                component=track.component,
                span=track.span,
                source=dict(corners=visible, outline=src.outline or src.corners),
                marks=[m.model_dump() for m in track.marks],
            )
        )
    return dict(size=spec.size, tracks=tracks, blend=spec.blend, smooth=spec.smooth)


def _python():
    home = runtime.fastmetal_home()
    if not home:
        home = (
            Path(os.environ.get("FASTVIDEO_AI_HOME", Path.home() / "AI工作台")) / "01程序/FastVideo"
        )
    binary = runtime.fastmetal_python(home)
    if not binary:
        raise ValueError("请先在运行环境配置 FastVideo 目录，跟踪需要 OpenCV、NumPy 和 PyAV")
    return binary.absolute()


def _run(folder):
    python = _python()
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT")
        if k in os.environ
    }
    env.update(PYTHONNOUSERSITE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    for module, flags in [("codec", ["decode"]), ("engine", []), ("codec", ["encode"])]:
        try:
            proc = subprocess.run(
                [str(python), "-m", "prop_motion." + module, *flags, str(folder)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("跟踪超时，请缩短视频") from exc
        if proc.returncode:
            if b"ModuleNotFoundError" in proc.stderr:
                raise ValueError("FastVideo 环境需包含 OpenCV、NumPy 和 PyAV")
            reason = proc.stdout.decode("utf-8", "replace").strip()
            if proc.returncode == 2 and reason and len(reason) <= 90 and "/" not in reason:
                raise ValueError(reason)
            raise ValueError("视频解析或跟踪失败，请检查编码与关键帧")


def _result(folder, digest, spec):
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


def preview(project, key, actor, payload, upload):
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
            plan = _plan(project, key, spec, folder)
            (folder / "plan.json").write_text(json.dumps(plan))
            _run(folder)
            sample_fill.authorize(project, actor)
            if _plan(project, key, spec) != plan:
                raise ValueError("模板已变化，需重新预览")
            return _result(folder, digest, spec)
    finally:
        _SLOT.release()
