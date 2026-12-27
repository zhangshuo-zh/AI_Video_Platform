"""只使用指定合成快照。母版逐字节拷贝，派生尺寸保留全部画面。"""
from __future__ import annotations

import errno
import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

from config import FFMPEG_BIN

from . import encoding, subtitles, validators
from .service import CompositionConflict, CompositionInvalid

PROFILES = {"landscape": (1920, 1080), "portrait": (1080, 1920), "square": (1080, 1080), "review": (1280, 720)}
TRACKS = {"dialogue": "对白", "narration": "旁白", "music": "配乐", "sfx": "音效", "original": "原声"}
WAV = ["-ac", "2", "-ar", "48000", "-c:a", "pcm_s24le", "-rf64", "auto"]


def captions(timeline):
    subs = timeline.get("subtitles") or []
    text = subs[0].get("text") if subs else timeline.get("draft_srt")
    if not text:
        return [], "none"
    cues, invalid = subtitles.cue_intervals(text)
    if invalid or not cues or any(not cue["text"].strip() for cue in cues):
        return [], "invalid"
    return cues, "burn" if subs else "sidecar"


def groups(timeline):
    kinds = {clip["kind"] for clip in timeline.get("audio", [])}
    return {k: label for k, label in TRACKS.items() if k in kinds}


def _encode(args: list[str], target: Path, duration: int, *, size=None, sound=True):
    cmd = [FFMPEG_BIN, "-nostdin", "-loglevel", "error", "-xerror", "-n", *args,
           "-map_metadata", "-1", "-map_chapters", "-1", str(target)]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=min(7200, 60 + duration / 100))
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        raise CompositionConflict("导出超时或找不到 FFmpeg，请检查本机环境并减少规格重试") from exc
    if proc.returncode:
        raise CompositionConflict(f"{target.name} 导出失败，请检查本机空间和编码器")
    info = validators.inspect(target, demuxer="mov" if size else "wav", timings=True)
    if size:
        validators.check_video_format(info)
    if (not info["duration_ms"] or abs(info["duration_ms"] - duration) > (120 if size else 2)
            or info["has_audio"] != sound or bool(size) != info["has_video"]
            or (size and (info["width"], info["height"]) != size)
            or (not size and info["audio_codecs"] != ["pcm_s24le"])):
        raise CompositionConflict(f"{target.name} 规格或时长校验失败，请重新核对成片")
    return info


def _write(archive, name, content, **fields):
    digest = hashlib.sha256()
    if isinstance(content, Path):
        with content.open("rb") as src, archive.open(name, "w", force_zip64=True) as out:
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
    else:
        data = content.encode("utf-8")
        digest.update(data)
        archive.writestr(name, data)
    return {"path": name, "bytes": archive.getinfo(name).file_size, "sha256": digest.hexdigest(), **fields}


def _video(info):
    return {k: info[k] for k in ("width", "height", "duration_ms", "fps", "has_audio")}


def _audio(archive, work, source, timeline, params, options, duration):
    files = []
    for stem in (["mix"] if options["mix"] else []) + options["stems"]:
        target = work / (stem + ".wav")
        if stem == "mix":
            # 总混音直接取成片 AAC，避免重新混音替换实际交付声音。
            samples = duration * 48
            args = ["-protocol_whitelist", "file", "-f", "mov", "-i", str(source), "-map", "0:a:0",
                    "-af", f"aresample=48000:first_pts=0,atrim=end_sample={samples},apad=whole_len={samples}"]
        else:
            args, maps, _ = encoding.audio_args(
                timeline, video_inputs_count=0, bgm_ducking=params.get("bgm_ducking", True),
                independent_levels="audio_gains_db" in params or bool(timeline.get("foley")),
                total_ms=duration, stem=stem)
            args.extend(maps)
        info = _encode([*args, *WAV], target, duration)
        files.append(_write(archive, "audio/" + target.name, target, duration_ms=info["duration_ms"]))
        target.unlink()
    return files


def build(work, manifest, source, timeline, params, metrics):
    options = manifest["options"]
    duration = metrics["duration_ms"]
    audio_count = len(options["stems"]) + int(options["mix"])
    audio_bytes = duration * 288 * (audio_count + bool(audio_count))
    need = source.stat().st_size * (1 + len(options["profiles"])) + audio_bytes + 32 * 1024**2
    if shutil.disk_usage(work).free < need:
        raise OSError(errno.ENOSPC, "交付目录空间不足")
    path = work / "package.zip"
    files = manifest["files"]
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as archive:
        master = _write(archive, "video/master.mp4", source, **_video(metrics))
        if master["sha256"] != manifest["source_sha256"]:
            raise CompositionConflict("封包中成片已改变，请重新检查")
        files.append(master)
        for key in options["profiles"]:
            width, height = PROFILES[key]
            target = work / (key + ".mp4")
            vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                  f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
            info = _encode(["-protocol_whitelist", "file", "-f", "mov", "-i", str(source),
                            "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, "-c:v", "libx264", "-preset", "fast",
                            "-crf", "23" if key == "review" else "18", "-pix_fmt", "yuv420p", "-threads", "4",
                            "-c:a", "copy", "-movflags", "+faststart"], target, duration,
                           size=(width, height), sound=metrics["has_audio"])
            if abs((info.get("fps") or 0) - (metrics.get("fps") or 0)) > 0.1:
                raise CompositionConflict(f"{key} 的导出帧率与母版不符")
            files.append(_write(archive, "video/" + target.name, target, **_video(info)))
            target.unlink()
        cues, _ = captions(timeline)
        for ext in options["subtitles"]:
            try:
                text = subtitles.timed_text(cues, subtitles.end_limit(metrics), vtt=ext == "vtt")
            except subtitles.SubtitleInvalid as exc:
                raise CompositionInvalid(exc.message) from exc
            files.append(_write(archive, "subtitles/master." + ext, text, cues=len(cues)))
        files.extend(_audio(archive, work, source, timeline, params, options, duration))
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))
        title = f"第 {manifest['episode_seq']} 集 · 合成 v{manifest['version']} · 交付 D{manifest['revision']:02d}"
        lines = [title, "母版保留原始画面。其他比例等比补边。独立字幕请在播放器内加载。",
                 "WAV 以片头为零点，48 kHz 双声道 24 bit。分轨单独渲染，不保证相加等于总混音。",
                 f"成片模式 {manifest['mode']} · 字幕来源 {manifest['caption_source']}",
                 f"整片签字 #{manifest['sign_id']} · 质检 {manifest['quality']['checked_at']}",
                 f"异常 {manifest['quality']['errors']} 项 · 提示 {manifest['quality']['warnings']} 项"
                 + ("（已复核）" if manifest['quality']['confirmed_at'] else ""), "",
                 *[f"{entry['sha256']}  {entry['path']}  ({entry['bytes']} B)" for entry in files]]
        archive.writestr("交付清单.txt", "\n".join(lines) + "\n")
    return path
