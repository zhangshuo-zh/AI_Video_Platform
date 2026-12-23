"""工作版声音片段的定位与校验。音频中心、成片快照和历史复剪共同使用。"""
from __future__ import annotations

from composition import validators


def placement(kind: str, shot_id: int | None, starts: dict[int, int], offset_ms: int) -> int:
    # 配乐保持原来的整集锚点。整集旁白、环境音也以片头为基准。
    base = 0 if kind == "music" or not shot_id else starts.get(shot_id, 0)
    return base + offset_ms


def source(row) -> dict:
    return {"source_root": "files" if (row["path"] or "").startswith("audio/") else "jobs",
            "path": row["path"]}


def track(row, starts: dict[int, int], *, freeze: bool) -> dict:
    """只在入片时计算并冻结文件摘要。预览元数据按文件身份缓存。"""
    media = source(row)
    if row["job_id"] and not (media["path"] or "").replace("\\", "/").startswith(f"{row['job_id']}/"):
        raise ValueError("声音文件与所属作业不匹配")
    target = validators.resolve_timeline_audio(row["project_id"], media)
    if target is None:
        raise ValueError("已就绪，但文件不在了")
    try:
        digest = validators.media_digest(target) if freeze else None
        length = row["duration_ms"]
        if not length:
            info = validators.inspect_bound(target, digest or "metadata")
            if not info["has_audio"]:
                raise ValueError("文件中没有声音轨道")
            length = info["duration_ms"]
        if not length or length <= 0:
            raise ValueError("无法确认声音时长")
        size = target.stat().st_size
    except (validators.MediaInvalid, OSError) as exc:
        raise ValueError("无法使用，请检查音频文件") from exc
    offset = int(row["offset_ms"])
    gain = float(row["clip_gain_db"])
    return {
        "clip_id": int(row["id"]), "kind": row["kind"], "speaker": row["speaker"],
        **media, "sha256": digest, "bytes": size, "shot_id": row["shot_id"],
        "start_ms": placement(row["kind"], row["shot_id"], starts, offset),
        "duration_ms": length, "offset_ms": offset, "clip_gain_db": gain, "gain_db": gain,
    }
