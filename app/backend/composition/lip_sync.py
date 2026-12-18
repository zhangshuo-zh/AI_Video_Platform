"""入队与 FFmpeg 执行共用的对口型媒体归属校验。"""
import json
from pathlib import Path

import config
from db import read_snapshot
from paths import resolve_uploaded_audio
from repositories import lip_sync_media as media


class LipSyncInvalid(ValueError):
    pass


_SUFFIXES = {
    "audio": {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac"},
    "video": {".mp4", ".mov", ".webm", ".m4v", ".mkv"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
}


def _resolve_lip_sync_file(conn, project_id: int, raw: object, kind: str) -> Path:
    error = LipSyncInvalid("对口型媒体不存在、格式不符或不属于当前项目")
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or "\\" in raw:
        raise error
    raw = raw.strip()
    files_url = raw.startswith(("/files/", "/api/files/"))
    rel = Path(raw.removeprefix("/api/files/").removeprefix("/files/"))
    jobs_root = config.JOBS_DIR.resolve()
    if rel.is_absolute():
        # 旧产物清单和产线条件图可能使用绝对路径，仍须按作业及清单核对。
        if files_url or not rel.is_relative_to(jobs_root):
            raise error
        rel = rel.relative_to(jobs_root)
    parts = rel.parts
    if ".." in parts or rel.suffix.lower() not in _SUFFIXES[kind]:
        raise error
    root = config.FILES_DIR.resolve()
    if len(parts) == 3 and parts[1] == "outputs" and not files_url:
        root = jobs_root
        if not parts[0].isascii() or not parts[0].isdecimal():
            raise error
        job = media.manifest(conn, project_id, parts[0])
        try:
            manifest = json.loads(job[0] or "[]") if job else []
        except ValueError:
            raise error from None
        if (not isinstance(manifest, list)
                or (str(rel) not in manifest and str(root / rel) not in manifest)):
            raise error
    elif len(parts) == 3 and parts[:2] == ("audio", str(project_id)) and kind == "audio":
        audio = resolve_uploaded_audio(project_id, str(rel))
        if audio is None or not media.ready_audio(conn, project_id, str(rel)):
            raise error
        return audio
    elif len(parts) == 2 and parts[0].isascii() and parts[0].isdecimal() and kind == "image":
        if not media.project_asset(conn, project_id, parts[0]):
            raise error
    elif not (kind == "image" and len(parts) == 3 and parts[:2] == ("shots", str(project_id))):
        raise error

    target = root / rel
    try:
        if target.resolve() != target or not target.is_file():
            raise error
    except (OSError, RuntimeError):
        raise error from None
    return target


def resolve_lip_sync_inputs(project_id: int, params: dict) -> tuple[Path, dict[str, Path]]:
    if project_id is None:
        raise LipSyncInvalid("对口型作业缺少所属项目")
    with read_snapshot() as conn:
        audio = _resolve_lip_sync_file(conn, project_id, params.get("audio_path"), "audio")
        if params.get("clip_id") is not None:
            clip_id = params["clip_id"]
            row = media.audio_clip(conn, project_id, str(clip_id))
            if not row or _resolve_lip_sync_file(conn, project_id, row["path"], "audio") != audio:
                raise LipSyncInvalid("对口型音频素材与当前项目或音频路径不匹配")
        sources = {kind: _resolve_lip_sync_file(conn, project_id, params[f"source_{kind}"], kind)
                   for kind in ("video", "image") if params.get(f"source_{kind}")}
        if not sources:
            raise LipSyncInvalid("对口型作业缺少源视频或关键帧图片")
    return audio, sources
