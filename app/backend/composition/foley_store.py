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
from composition.foley_recipe import COAST, RAIN, groups_for
from media_upload import MediaCopy
from pilots import enabled

# Public aliases retained for old importers.
SOURCES = tuple(member for group in COAST["groups"].values() for member in group["members"])
TRACKS = {key: group["label"] for key, group in COAST["groups"].items()}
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
    return read(project_id, pointer.read_text())


def read(project_id: int, revision: str) -> dict:
    folder = revision_dir(project_id, revision)
    try:
        recipe = json.loads((folder / "recipe.json").read_text())
        groups_for(recipe)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, "已存拟音清单格式无效") from exc
    return {"revision": revision, "recipe": recipe}


def catalog(project_id: int) -> dict:
    root = project_dir(project_id)
    pointer = root / "latest"
    versions = []
    for path in root.glob("*/recipe.json"):
        revision = path.parent.name
        if not re.fullmatch(r"[0-9a-f]{32}", revision):
            continue
        try:
            recipe = read(project_id, revision)["recipe"]
            preset = RAIN if recipe.get("version") == 2 else COAST
            versions.append({"revision": revision, "duration": recipe["duration"],
                             "version": preset["version"], "title": preset["title"],
                             "saved_at": path.stat().st_mtime})
        except (HTTPException, OSError):
            continue  # An unreadable historical revision must not hide the others.
    return {"coast": COAST, "rain": RAIN if enabled("foley_v2") else None,
            "latest": pointer.read_text() if pointer.is_file() else None,
            "versions": sorted(versions, key=lambda item: item["saved_at"], reverse=True)}


def _ensure_enabled(recipe: dict) -> None:
    if recipe.get("version", 1) == 2 and not enabled("foley_v2"):
        raise HTTPException(403, "室内雨夜试点已关闭，已存版本仅供回听")


def _save_track(upload, path, count):
    with path.open("xb") as target:
        stream = MediaCopy(upload.file, target, WAV_LIMIT, "拟音 WAV 超出大小限制")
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
        stream.finish(upload.size)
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
        groups = groups_for(recipe)
        _ensure_enabled(recipe)
        seconds = recipe["duration"]
        for name in recipe["tracks"]:
            recipe["tracks"][name]["file"] = f"{name}.wav"
        data = json.dumps(recipe, ensure_ascii=False, allow_nan=False)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError) as exc:
        raise HTTPException(422, "拟音清单格式无效") from exc
    expected = {f"source-{name}" for name in recipe["tracks"]} | {f"mix-{name}" for name in groups}
    if set(uploads) != expected:
        raise HTTPException(422, f"需要 {len(recipe['tracks'])} 条源 WAV 和 {len(groups)} 条已渲染分轨")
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
    frozen = read(project_id, revision)
    recipe = frozen["recipe"]
    _ensure_enabled(recipe)
    if abs(recipe["duration"] * 1000 - duration_ms) > 2:
        raise HTTPException(422, "拟音与正式成片时间线时长不一致")
    manifest = folder / "tracks.json"
    try:
        tracks = json.loads(manifest.read_text()) if manifest.exists() else None
        if tracks is None and recipe.get("version") == 2:
            raise ValueError
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "拟音校验清单损坏或缺失") from exc

    def verify(key: str) -> tuple[Path, str]:
        path = folder / f"{key}.wav"
        try:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if tracks is not None and tracks[key]["sha256"] != digest:
                raise ValueError
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(422, f"拟音分轨 {key} 缺失或校验失败") from exc
        return path, digest

    frozen["source_sha256"] = {name: verify(f"source-{name}")[1] for name in recipe["tracks"]}
    audio = []
    for name, group in groups_for(recipe).items():
        path, checksum = verify(f"mix-{name}")
        audio.append({
            "kind": "sfx", "speaker": group["label"], "path": jobfiles.relative(path),
            "start_ms": 0, "duration_ms": duration_ms, "bytes": path.stat().st_size,
            "sha256": checksum,
        })
    return frozen, audio
