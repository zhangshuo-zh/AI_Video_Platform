"""按集读出工作版声轨，试听时重算版本，只处理选择区间的声音。"""
from __future__ import annotations

import io
import subprocess
import threading
import wave

from composition import validators
from composition.audio_tracks import placement, track
from composition.encoding import audio_args, snapshot_digest
from composition.working_timing import working_timing
from config import FFMPEG_BIN
from repositories.audio import clips
from repositories.content import shots
from services.audio import _character_index, _extract_shot_dialogue, _resolve_character_voice
from services.jobs import shot_asset_ids

_LISTENERS = threading.BoundedSemaphore(2)


def _plan(project_id: int, episode_id: int, *, use_video: bool, voices: bool):
    raw = shots.list_by_episode(episode_id)
    timed, starts, total = working_timing(project_id, episode_id, raw, use_video=use_video)
    by_shot = {s["id"]: s for s in raw}
    names, profiles = _character_index(project_id) if voices else ({}, {})
    for item, shot in zip(timed, raw, strict=True):
        item["roles"] = sorted(shot_asset_ids(shot).intersection(profiles))
        line = _extract_shot_dialogue(shot, profiles, names) if voices else None
        item["line"] = {"speaker": line[0], "text": line[1]} if line else None
    rows = []
    sounds = []
    for clip in clips.list(project_id, None, episode_id):
        sid = clip["shot_id"]
        role = None
        ambiguous = False
        if voices and clip["kind"] in ("dialogue", "narration"):
            speaker, choice = _resolve_character_voice(
                project_id, clip["speaker"], sid, by_name=names, by_id=profiles, shot_row=by_shot.get(sid))
            role = choice.get("asset_id")
            ambiguous = not role and speaker.lower() in names
        start = placement(clip["kind"], sid, starts, clip["offset_ms"])
        info = {"clip_id": clip["id"], "role": role, "ambiguous": ambiguous, "start_ms": start,
                "duration_ms": None, "error": "", "revision": clip["mix_revision"], "status": clip["status"]}
        if clip["status"] == "ready":
            try:
                sound = track(clip, starts, freeze=False)
                info["duration_ms"] = sound["duration_ms"]
                if total and start >= total:
                    raise ValueError("入点在片尾之后")
                if clip["mix_enabled"]:
                    sounds.append(sound)
            except ValueError as exc:
                info["error"] = str(exc)
        info["enabled"] = bool(clip["mix_enabled"])
        info.update(kind=clip["kind"], speaker=clip["speaker"], shot_id=sid,
                    offset_ms=clip["offset_ms"], gain_db=clip["clip_gain_db"])
        rows.append(info)
    # 只把声音和有效剪点纳入版本。能否看角色资料不能改变同一份混音的身份。
    timing = [{k: s[k] for k in ("shot_id", "start_ms", "trim_in_ms", "duration_ms", "binding")} for s in timed]
    levels = [{k: v for k, v in row.items() if k not in {"role", "ambiguous", "kind", "speaker", "shot_id", "offset_ms", "gain_db"}} for row in rows]
    revision = snapshot_digest({"project": project_id, "episode": episode_id,
                                "timing": timing, "total": total, "sounds": sounds, "tracks": levels})
    return {"voices": list(profiles.values()), "shots": timed, "tracks": rows,
            "total_ms": total, "revision": revision}, sounds


def audio_overview(project_id: int, episode_id: int, permissions) -> dict:
    return _plan(project_id, episode_id, use_video="job:read" in permissions,
                 voices="asset:read" in permissions)[0]


def audio_audition(project_id: int, episode_id: int, permissions, request) -> bytes:
    """仅试听已保存的独立音轨。共用正式混音滤镜，结果直接返回，不生成作业或磁盘缓存。"""
    if not _LISTENERS.acquire(blocking=False):
        raise ValueError("正在试听其他片段，请稍后再试")
    try:
        data, sounds = _plan(project_id, episode_id, use_video=True, voices="asset:read" in permissions)
        if request.revision != data["revision"]:
            raise ValueError("分镜或混音已经变化，请刷新后试听")
        bad = next((r for r in data["tracks"] if r["enabled"] and r["error"]), None)
        if bad:
            raise ValueError(f"音频素材 #{bad['clip_id']} {bad['error']}")
        start = request.start_ms
        end = min(start + 12_000, data["total_ms"])
        if start >= end:
            raise ValueError("请选择片尾之前的试听位置")
        window = [t for t in sounds if t["start_ms"] < end + 100
                  and t["start_ms"] + t["duration_ms"] + 250 > start]
        if not window:
            raise ValueError("这一段没有已选声音，请换个位置试听")
        if len(window) > 32:
            raise ValueError("同一试听区间最多可混合 32 条素材")
        args, _, _ = audio_args({"project_id": project_id, "audio": window},
                                 video_inputs_count=0, bgm_ducking=True,
                                 independent_levels=True, total_ms=end)
        command = [FFMPEG_BIN, "-nostdin", "-v", "error", *args, "-map", "[a]",
                   "-ss", f"{start/1000:.3f}", "-t", f"{(end-start)/1000:.3f}",
                   "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
        proc = subprocess.run(command, capture_output=True, timeout=20)
        if proc.returncode or len(proc.stdout) < 44:
            raise ValueError("试听失败，请检查音频格式和 FFmpeg 环境")
        # WAV 长度需已知，Safari 才能准确拖动和定位。
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", ""))
            wav.writeframes(proc.stdout)
        return buffer.getvalue()
    except (subprocess.TimeoutExpired, OSError, validators.MediaInvalid) as exc:
        raise ValueError("本机混音失败，请确认文件可读、FFmpeg 可用或缩短素材") from exc
    finally:
        _LISTENERS.release()
