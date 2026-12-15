"""Immutable project foley revisions consumed by formal composition timelines."""
import hashlib
import json
import re
import shutil
import uuid
import wave
from pathlib import Path
from typing import BinaryIO, cast

from fastapi import HTTPException, UploadFile

import jobfiles
from config import JOBS_DIR

SOURCES = ("surf", "wind", "steps", "cloth", "disc", "ring")
TRACKS = {"surf": "海浪", "wind": "风声", "action": "动作拟音", "ring": "阵纹共鸣"}
WAV_LIMIT = 48_000 * 4 * 120 + 65536


def project_dir(project_id: int) -> Path:
    return JOBS_DIR / "foley" / str(project_id)


def revision_dir(project_id: int, revision: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", revision):
        raise HTTPException(404, "拟音版本不存在")
    path = project_dir(project_id) / revision
    if not (path / "recipe.json").is_file():
        raise HTTPException(404, "拟音版本不存在")
    return path


def latest(project_id: int) -> dict | None:
    pointer = project_dir(project_id) / "latest"
    if not pointer.is_file():
        return None
    revision = pointer.read_text()
    folder = revision_dir(project_id, revision)
    return {"revision": revision, "recipe": json.loads((folder / "recipe.json").read_text())}


class _WaveCopy:
    """wave 按顺序读取时同步落盘并摘要，故意不暴露 seek/tell。"""

    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, size=-1):
        chunk = self.source.read(min(size, 256 * 1024) if size >= 0 else 256 * 1024)
        self.size += len(chunk)
        if self.size > WAV_LIMIT:
            raise HTTPException(413, "拟音 WAV 超出大小限制")
        self.target.write(chunk)
        self.digest.update(chunk)
        return chunk


def _save_track(upload, path, count):
    with path.open("xb") as target:
        stream = _WaveCopy(upload.file, target)
        with wave.open(cast(BinaryIO, stream), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(),
                    wav.getnframes()) != (2, 2, 48_000, count):
                raise ValueError
            remaining = count * 4
            while remaining:
                block = wav.readframes(min(remaining // 4, 65536))
                if not block or len(block) % 4:
                    raise ValueError
                remaining -= len(block)
        # 保留 data 块之后的元数据，摘要覆盖整个原文件。
        while stream.read(256 * 1024):
            pass
        if stream.size != upload.size:
            raise ValueError
    return {"sha256": stream.digest.hexdigest(), "bytes": stream.size,
            "channels": 2, "sample_rate": 48000, "sample_width": 2, "frames": count}


def _reuse_track(path: Path, existing: Path, digest: str) -> None:
    # 仅链接已验证、永不原地写入的历史分轨。文件系统不支持硬链接时保留新文件。
    try:
        with existing.open("rb") as previous:
            if hashlib.file_digest(previous, "sha256").hexdigest() != digest:
                return
        link = path.with_suffix(".link")
        link.hardlink_to(existing)
        link.replace(path)
    except OSError:
        path.with_suffix(".link").unlink(missing_ok=True)


def _track_index(root: Path) -> dict[str, Path]:
    index = {}
    for manifest in root.glob("*/tracks.json"):
        if not re.fullmatch(r"[0-9a-f]{32}", manifest.parent.name):
            continue
        try:
            tracks = json.loads(manifest.read_text())
            for key, info in tracks.items():
                if re.fullmatch(r"(source|mix)-[a-z]+", key):
                    index[info["sha256"]] = manifest.parent / f"{key}.wav"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return index


def save(project_id: int, raw: str, uploads: dict[str, UploadFile]) -> dict:
    try:
        if len(raw) > 100_000:
            raise ValueError
        recipe = json.loads(raw)
        seconds = float(recipe["duration"])
        if (not .025 <= seconds <= 120 or set(recipe["tracks"]) != set(SOURCES)
                or not isinstance(recipe["cues"], list) or len(recipe["cues"]) > 200):
            raise ValueError
        recipe["duration"] = seconds
        for name in SOURCES:
            recipe["tracks"][name]["file"] = f"{name}.wav"
        data = json.dumps(recipe, ensure_ascii=False, allow_nan=False)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(422, "拟音清单格式无效") from exc
    expected = {f"source-{name}" for name in SOURCES} | {f"mix-{name}" for name in TRACKS}
    if set(uploads) != expected:
        raise HTTPException(422, "需要六条源 WAV 和四条已渲染分轨")
    root = project_dir(project_id)
    root.mkdir(parents=True, exist_ok=True)
    revision = uuid.uuid4().hex
    staging = root / f".{revision}"
    staging.mkdir()
    try:
        index = _track_index(root)
        tracks = {}
        for key, upload in uploads.items():
            if upload.size is None or not 0 < upload.size <= WAV_LIMIT:
                raise HTTPException(413, "拟音 WAV 超出大小限制")
            try:
                path = staging / f"{key}.wav"
                tracks[key] = _save_track(upload, path, round(seconds * 48_000))
            except (wave.Error, ValueError, EOFError) as exc:
                raise HTTPException(422, f"{key} 需要与清单等长的双声道 PCM16 WAV") from exc
            digest = tracks[key]["sha256"]
            if digest in index:
                _reuse_track(path, index[digest], digest)
            index[digest] = path
        (staging / "tracks.json").write_text(json.dumps(tracks))
        (staging / "recipe.json").write_text(data, encoding="utf-8")
        staging.rename(root / revision)
        pointer = root / f".latest-{revision}"
        pointer.write_text(revision)
        pointer.replace(root / "latest")
    finally:
        if staging.is_dir():
            shutil.rmtree(staging)
    return {"revision": revision, "recipe": recipe}


def freeze(project_id: int, revision: str, duration_ms: int) -> tuple[dict, list[dict]]:
    folder = revision_dir(project_id, revision)
    recipe = json.loads((folder / "recipe.json").read_text())
    if abs(recipe["duration"] * 1000 - duration_ms) > 2:
        raise HTTPException(422, "拟音与正式成片时间线时长不一致")
    audio = []
    for name, label in TRACKS.items():
        path = folder / f"mix-{name}.wav"
        if not path.is_file():
            raise HTTPException(422, f"缺少冻结分轨 {label}")
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        audio.append({
            "kind": "sfx", "speaker": label, "path": jobfiles.relative(path),
            "start_ms": 0, "duration_ms": duration_ms, "bytes": path.stat().st_size,
            "sha256": checksum,
        })
    return {"revision": revision, "recipe": recipe}, audio
