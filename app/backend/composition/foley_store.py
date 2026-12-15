"""Immutable project foley revisions consumed by formal composition timelines."""
import hashlib
import json
import re
import uuid
import wave
from pathlib import Path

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
        for key, upload in uploads.items():
            if upload.size is None or not 0 < upload.size <= WAV_LIMIT:
                raise HTTPException(413, "拟音 WAV 超出大小限制")
            try:
                with wave.open(upload.file, "rb") as wav:
                    count = round(seconds * 48_000)
                    if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(),
                            wav.getnframes()) != (2, 2, 48_000, count):
                        raise ValueError
                    if len(wav.readframes(count)) != count * 4:
                        raise ValueError
            except (wave.Error, ValueError, EOFError) as exc:
                raise HTTPException(422, f"{key} 需要与清单等长的双声道 PCM16 WAV") from exc
            upload.file.seek(0)
            (staging / f"{key}.wav").write_bytes(upload.file.read(WAV_LIMIT))
        (staging / "recipe.json").write_text(data, encoding="utf-8")
        staging.rename(root / revision)
        pointer = root / f".latest-{revision}"
        pointer.write_text(revision)
        pointer.replace(root / "latest")
    finally:
        if staging.is_dir():
            import shutil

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
