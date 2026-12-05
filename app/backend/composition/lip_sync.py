"""入队与 FFmpeg 执行共用的对口型媒体归属校验。"""
import json
from pathlib import Path

import config
from db import get_conn


class LipSyncInvalid(ValueError):
    pass


_SUFFIXES = {
    "audio": {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac"},
    "video": {".mp4", ".mov", ".webm", ".m4v", ".mkv"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
}


def _resolve_lip_sync_file(conn, project_id: int, raw: str, kind: str) -> Path:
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
        job = conn.execute(
            "SELECT result_paths_json FROM job WHERE id = ? AND project_id = ? AND status = 'succeeded'",
            (parts[0], project_id)).fetchone()
        try:
            manifest = json.loads(job[0] or "[]") if job else []
        except ValueError:
            raise error from None
        if (not isinstance(manifest, list)
                or (str(rel) not in manifest and str(root / rel) not in manifest)):
            raise error
    elif len(parts) == 3 and parts[:2] == ("audio", str(project_id)) and kind == "audio":
        if not conn.execute("SELECT 1 FROM audio_clip WHERE project_id = ? AND path = ? AND status = 'ready'",
                            (project_id, str(rel))).fetchone():
            raise error
    elif len(parts) == 2 and parts[0].isascii() and parts[0].isdecimal() and kind == "image":
        if not conn.execute("SELECT 1 FROM asset WHERE id = ? AND project_id = ?",
                            (parts[0], project_id)).fetchone():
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
    with get_conn() as conn:
        audio = _resolve_lip_sync_file(conn, project_id, params.get("audio_path"), "audio")
        if params.get("clip_id") is not None:
            clip_id = params["clip_id"]
            row = conn.execute(
                "SELECT path FROM audio_clip WHERE id = ? AND project_id = ? AND status = 'ready'",
                (str(clip_id), project_id)).fetchone()
            if not row or _resolve_lip_sync_file(conn, project_id, row["path"], "audio") != audio:
                raise LipSyncInvalid("对口型音频素材与当前项目或音频路径不匹配")
        sources = {kind: _resolve_lip_sync_file(conn, project_id, params[f"source_{kind}"], kind)
                   for kind in ("video", "image") if params.get(f"source_{kind}")}
        if not sources:
            raise LipSyncInvalid("对口型作业缺少源视频或关键帧图片")
    return audio, sources
