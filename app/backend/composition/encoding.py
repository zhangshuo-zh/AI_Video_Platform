"""全片与局部合成共享的 FFmpeg 参数。时间线仍由 Worker 在执行前后核验。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from config import COMPOSE_CRF, COMPOSE_PRESET

from composition.aac import AAC_ENCODER
from composition import validators
from composition.validators import MediaInvalid


def snapshot_digest(timeline: dict) -> str:
    return hashlib.sha256(json.dumps(timeline, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def concat_line(path: Path) -> str:
    # concat 清单用的是 FFmpeg 自己的转义：单引号写成 '\''，反斜杠写成 \\
    text = str(path).replace("\\", "\\\\").replace("'", "'\\''")
    return f"file '{text}'"


def video_filters(shot: dict, width: int, height: int, encode_fps: float) -> str:
    trim_in_ms = max(0, int(shot.get("trim_in_ms") or 0))
    trim_out_ms = max(0, int(shot.get("trim_out_ms") or 0))
    transition = str(shot.get("transition") or "cut")
    dur_ms = max(100, int(shot.get("duration_ms") or 0))
    seg_parts: list[str] = []
    if trim_in_ms > 0 or trim_out_ms > 0:
        trim_expr = f"trim=start={trim_in_ms / 1000.0:.3f}"
        if trim_out_ms > 0:
            trim_expr += f":end={trim_out_ms / 1000.0:.3f}"
        seg_parts.append(f"{trim_expr},setpts=PTS-STARTPTS")
    else:
        seg_parts.append("setpts=PTS-STARTPTS")
    seg_parts.append(
        f"fps={encode_fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p"
    )
    if transition == "fade_black":
        dur_s = dur_ms / 1000.0
        fade_d = min(0.35, dur_s * 0.25)
        out_st = max(0.0, dur_s - fade_d)
        seg_parts.append(
            f"fade=t=in:st=0:d={fade_d:.3f},fade=t=out:st={out_st:.3f}:d={fade_d:.3f}"
        )
    return ",".join(seg_parts)


def video_codec(fps: float) -> list[str]:
    return ["-c:v", "libx264", "-preset", COMPOSE_PRESET, "-crf", str(COMPOSE_CRF),
            "-pix_fmt", "yuv420p", "-r", str(fps)]


def audio_args(timeline: dict, *, video_inputs_count: int, bgm_ducking: bool,
               independent_levels: bool, total_ms: int, stem: str | None = None) -> tuple[list[str], list[str], bool]:
    """返回音频输入与滤镜、音频输出参数及是否实际触发了配乐压低。"""
    argv: list[str] = []
    maps: list[str] = []
    audio = timeline.get("audio") or []
    audio_inputs: list[Path] = []
    for clip in audio:
        target = validators.resolve_timeline_audio(int(timeline["project_id"]), clip)
        if target is None:
            raise MediaInvalid(f"音频素材 #{clip.get('clip_id')} 的文件不在了")
        audio_inputs.append(target)
    # 分轨只加载该组输入，但配乐压低仍用完整时间线的对白区间。

    dialogue_windows: list[tuple[float, float]] = []
    if bgm_ducking and audio:
        for index, clip in enumerate(audio):
            if clip.get("kind") in ("dialogue", "narration"):
                s_ms = max(0, int(clip.get("start_ms") or 0))
                d_ms = int(clip.get("duration_ms") or 0)
                if d_ms <= 0:
                    try:
                        d_ms = int(validators.inspect(audio_inputs[index]).get("duration_ms") or 0)
                    except MediaInvalid:
                        d_ms = 0
                if d_ms <= 0:
                    d_ms = 2000
                dialogue_windows.append((s_ms / 1000.0, (s_ms + max(200, d_ms)) / 1000.0))

    # New mixes preserve each track's level. Old snapshots retain the historical amix law.
    has_extra_tracks = any(c.get("clip_id") is not None or c.get("kind") == "original" for c in audio)
    if stem:
        selected = [(clip, path) for clip, path in zip(audio, audio_inputs, strict=True) if clip["kind"] == stem]
        audio = [clip for clip, _ in selected]
        audio_inputs = [path for _, path in selected]
        if not audio:
            raise MediaInvalid("该版没有请求的音轨")
    for target in audio_inputs:
        argv += ["-protocol_whitelist", "file", "-i", str(target)] if stem else ["-i", str(target)]
    bgm_ducked = False
    # 画面与混音互不依赖，分别建图。即使源视频中途变更像素格式，音轨也不应重新初始化。
    if audio_inputs:
        audio_chains: list[str] = []
        labels = []
        for index, clip in enumerate(audio):
            start = max(0, int(clip.get("start_ms") or 0))
            labels.append(f"[a{index}]")
            format_chain = "aresample=48000,aformat=channel_layouts=stereo," if independent_levels else ""
            if clip.get("kind") == "original":
                # 同镜的首条音轨，先对齐容器起点，再按画面裁剪、叠化，最后移到成片时间线。
                offset = clip["trim_in_ms"] / 1000
                length = clip["duration_ms"] / 1000
                format_chain = ("aresample=48000:first_pts=0,aformat=channel_layouts=stereo,"
                                f"atrim=start={offset:.3f}:duration={length:.3f},asetpts=PTS-STARTPTS,")
                if fade := clip["fade_in_ms"]:
                    format_chain += f"afade=t=in:d={fade / 1000:.3f},"
                if fade := clip["fade_out_ms"]:
                    format_chain += f"afade=t=out:st={length - fade / 1000:.3f}:d={fade / 1000:.3f},"
            chain = f"[{video_inputs_count + index}:a:0]{format_chain}adelay={start}|{start}"
            gain = float(clip.get("gain_db", 0))
            if gain:
                chain += f",volume={gain:.3f}dB"
            if clip.get("kind") == "music" and bgm_ducking and dialogue_windows:
                if independent_levels:
                    # Attack leads speech by 100 ms, then release over 250 ms.
                    windows = [
                        f"clip((t-({st:.3f})+0.100)/0.100,0,1)*clip(({en:.3f}+0.250-t)/0.250,0,1)"
                        for st, en in dialogue_windows
                    ]
                    envelope = windows[0]
                    for window in windows[1:]:
                        envelope = f"max({envelope},{window})"
                    chain += f",volume='1-0.72*({envelope})':eval=frame"
                else:
                    enable_expr = "+".join(
                        f"between(t,{st:.3f},{en:.3f})" for st, en in dialogue_windows
                    )
                    chain += f",volume=0.28:enable='{enable_expr}'"
                bgm_ducked = True
            audio_chains.append(chain + f"[a{index}]")
        sample_mix = "amix=inputs={}:duration=longest:dropout_transition=0:normalize={}".format(
            len(labels), 0 if independent_levels else 1
        )
        # 输出已经固定 48 kHz。以一个采样为一刻度，避免 N/SR/TB 的浮点截断
        # 将第 773905 个采样的时间戳写成 773904，造成 AAC 中间包长短不一。
        sample_clock = "asettb=1/48000,asetpts=N"
        if independent_levels and has_extra_tracks:
            # 多路原声与延时混音在片尾可能丢失时间戳。限幅后按 48 kHz 样本数限长、
            # 有限补静音，再从样本重建时钟，不能靠无限 apad 等待时间戳触发截断。
            samples = total_ms * 48
            sample_mix += (f",alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={samples},"
                           f"apad=whole_len={samples},{sample_clock}")
        if stem:
            samples = total_ms * 48
            sample_mix += (f",aresample=48000,atrim=end_sample={samples},"
                           f"apad=whole_len={samples},{sample_clock}")
        audio_chains.append("".join(labels) + sample_mix + "[a]")
        argv += ["-filter_complex", ";".join(audio_chains)]
        maps += ["-map", "[a]"]
        if not stem:
            maps += [*AAC_ENCODER, "-b:a", "256k" if timeline.get("foley") else "192k"]
    else:
        maps += ["-an"]

    return argv, maps, bgm_ducked
