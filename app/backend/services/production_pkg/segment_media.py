"""恒帧率 MP4 的精确截帧和片段合成。只处理调用方已限定并校验归属的本地文件。"""
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import subprocess

from fastapi import HTTPException

from composition import aac
from config import FFMPEG_BIN, FFPROBE_BIN
from schemas.segment_rework import MAX_FRAMES

MAX_TRIM = 4
_MAX_AUDIO_PACKETS = 100_000
_MAX_OUTPUT = 1024 ** 3
_COLOR_TAGS = {"color_primaries": "color_primaries", "color_transfer": "color_trc",
               "color_space": "colorspace", "color_range": "range"}


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    fps: Fraction
    frames: int
    has_audio: bool
    color: str

    def describe(self) -> dict:
        return {"width": self.width, "height": self.height, "frame_count": self.frames,
                "duration_ms": round(self.frames * 1000 / self.fps), "has_audio": self.has_audio,
                "fps": float(self.fps), "fps_num": self.fps.numerator, "fps_den": self.fps.denominator}


_command: ContextVar[Callable[[list[str]], str] | None] = ContextVar("segment_command", default=None)


@contextmanager
def worker_commands(run):
    """Worker 使用带租约和取消检查的进程组，预览沿用短命令。"""
    token = _command.set(run)
    try:
        yield
    finally:
        _command.reset(token)


def _run(args: list[str]) -> str:
    run = _command.get()
    if run is not None:
        return run(args)
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True, timeout=180, encoding="utf-8").stdout
    except FileNotFoundError as exc:
        raise HTTPException(503, "服务端未安装 FFmpeg 或 ffprobe") from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(422, "片段解码或合成失败，请确认视频完整、格式正确且没有超时") from exc


def _input(path: Path) -> list[str]:
    return ["-protocol_whitelist", "file", "-f", "mov", "-i", str(path)]


def _ffmpeg(path: Path, *args: str) -> str:
    return _run([FFMPEG_BIN, "-v", "error", "-nostdin", "-xerror", "-threads", "2",
                 *_input(path), *args])


def _probe(path: Path, entries: str, *options: str) -> dict:
    return json.loads(_run([FFPROBE_BIN, "-v", "error", *options, *_input(path),
                            "-show_entries", entries, "-of", "json"]))


def inspect(path: Path) -> Video:
    """以实际包时间戳核对帧数与节拍。平均帧率相同的变帧率素材也不能用于逐帧替换。"""
    try:
        with path.open("rb") as stream:
            if stream.read(8)[4:] != b"ftyp":
                raise HTTPException(422, "请使用 H.264 编码的 MP4 视频")
    except OSError as exc:
        raise HTTPException(409, "视频文件已不可用，请重新核对版本") from exc
    try:
        streams = _probe(path, "stream=codec_type,codec_name,pix_fmt,width,height,r_frame_rate,"
                         "time_base,nb_frames,sample_aspect_ratio,duration_ts,"
                         + ",".join(_COLOR_TAGS) + ":stream_side_data=rotation")["streams"]
        videos = [s for s in streams if s["codec_type"] == "video"]
        audio = [s for s in streams if s["codec_type"] == "audio"]
        if len(videos) != 1 or len(audio) > 8 or sum(int(a["nb_frames"]) for a in audio) > _MAX_AUDIO_PACKETS:
            raise HTTPException(422, "仅支持单画面、最多 8 条音轨的短视频")
        video = videos[0]
        width, height = int(video["width"]), int(video["height"])
        if (video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"
                or video.get("sample_aspect_ratio", "1:1") != "1:1"
                or any(item.get("rotation") for item in video.get("side_data_list", []))
                or min(width, height) < 2 or max(width, height) > 4096 or width % 2 or height % 2):
            raise HTTPException(422, "请使用无旋转、方形像素、宽高为偶数且不超过 4096 的 H.264 yuv420p 视频")
        fps = Fraction(video["r_frame_rate"])
        frames = int(video["nb_frames"])
        if (not 1 <= fps <= 120 or fps.numerator > 1_000_000
                or not 1 <= frames <= MAX_FRAMES or frames / fps > 120):
            raise HTTPException(422, "请使用每秒 1 到 120 帧、时长不超过 120 秒的视频")
        packets = _probe(path, "packet=pts", "-select_streams", "v:0",
                         "-read_intervals", f"%+#{frames + 1}")["packets"]
        pts = sorted(int(item["pts"]) for item in packets)
        tick = Fraction(video["time_base"])
        step = 1 / (fps * tick)
        # MP4 的电影时间基常为毫秒。末帧时长受编辑列表舍入影响，内部各帧则只允许一个时基刻度误差。
        if (len(pts) != frames or pts[0] != 0 or len(set(pts)) != frames
                or any(abs(pts[i] - i * step) >= 1 for i in range(frames))
                or abs(int(video["duration_ts"]) * tick - frames / fps) > max(tick, Fraction(1, 1000))):
            raise HTTPException(422, "只支持时间轴从零开始的恒帧率视频，请先转换再返工")
        colors = {option: video.get(field, "unknown") for field, option in _COLOR_TAGS.items()}
        if not all(re.fullmatch(r"[a-z0-9-]+", value) for value in colors.values()):
            raise HTTPException(422, "视频色彩标签无法识别")
        color = ":".join(f"{k}={v}" for k, v in colors.items())
        return Video(width, height, fps, frames, bool(audio), color)
    except (KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
        raise HTTPException(422, "无法确认视频帧率和时间轴，请检查 MP4 文件") from exc


def check_range(video: Video, start: int, end: int) -> None:
    if not 0 <= start < end <= video.frames:
        raise HTTPException(422, f"帧区间无效，须满足 0 ≤ 入帧 < 出帧 ≤ {video.frames}")


def extract(path: Path, start: int, end: int, folder: Path) -> tuple[Path, Path]:
    check_range(inspect(path), start, end)
    count = 1 if end == start + 1 else 2
    _ffmpeg(path, "-map", "0:v:0", "-vf", f"select='eq(n,{start})+eq(n,{end - 1})'",
            "-fps_mode", "passthrough", "-frames:v", str(count), str(folder / "%d.png"))
    first, last = folder / "1.png", folder / f"{count}.png"
    if not first.is_file() or not last.is_file():
        raise HTTPException(422, "未能读取选区首尾帧，请检查原版")
    return first, last


def _hashes(path: Path) -> tuple[list[str], str]:
    """逐帧比对解码后的 YUV。同时核对音轨的编码负载、包时间戳及时间基。"""
    report = _ffmpeg(path, "-map", "0:v:0", "-map", "0:a?", "-c:v", "rawvideo",
                     "-pix_fmt", "yuv420p", "-c:a", "copy", "-fps_mode:v", "passthrough",
                     "-f", "framehash", "-hash", "sha256", "-")
    frames, audio = [], hashlib.sha256()
    for line in report.splitlines():
        if line.startswith("0,"):
            frames.append(line.split(",")[5].strip())
        elif (not line.startswith("#") or line.startswith("#extradata ")
              or (line.startswith("#tb ") and not line.startswith("#tb 0:"))):
            audio.update(line.encode())
    return frames, audio.hexdigest()


def _audio_copy_filters(source: Path) -> list[str]:
    # 音轨可能比画面短，且同一文件允许混用新旧 AAC。按 -map 0:a? 的轨序逐条判定。
    report = _run([FFPROBE_BIN, "-v", "error", "-select_streams", "a",
                   "-read_intervals", f"%+#{_MAX_AUDIO_PACKETS + 1}", *_input(source),
                   "-show_entries", "stream=index,codec_name,time_base,sample_rate:"
                   "packet=stream_index,duration:packet_side_data=discard_padding", "-of", "compact"])
    last = {}
    streams = []
    for line in report.splitlines():
        if line.startswith("packet|stream_index="):
            index = line.removeprefix("packet|stream_index=").partition("|")[0]
            last[index] = line
        elif line.startswith("stream|"):
            streams.append(dict(field.split("=", 1) for field in line.split("|") if "=" in field))
    tracks = [i for i, stream in enumerate(streams) if aac.short_tail(last.get(stream["index"], ""), stream)]
    return aac.copy_filters(tracks, FFMPEG_BIN, _run)


def _encode(source: Path, clip: Path, target: Path, video: Video, start: int, end: int) -> list[str]:
    """先按解码帧序裁切，再统一按原帧率重建 PTS。音轨只取原片，逐包复制。"""
    w, h, fps = video.width, video.height, video.fps
    filters, labels = [], []
    if start:
        filters.append(f"[0:v]trim=end_frame={start},setpts=PTS-STARTPTS[head]")
        labels.append("[head]")
    filters.append(f"[1:v]trim=end_frame={end - start},setpts=PTS-STARTPTS,"
                   f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                   f"crop={w}:{h},setsar=1,format=yuv420p,split[insert][expected]")
    labels.append("[insert]")
    if end < video.frames:
        filters.append(f"[0:v]trim=start_frame={end},setpts=PTS-STARTPTS[tail]")
        labels.append("[tail]")
    # 替换从第 0 帧开始时仍保留原片色彩标签，防止片段色彩信息改变其余画面的显示。
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0,setparams={video.color},"
                   f"settb=1/{fps.numerator},setpts=N*{fps.denominator}[out]")
    # 使用全帧内无损编码。部分 H.264 组合在帧间预测时即使 CRF=0，解码仍会有个别亮度值偏差。
    copy_filters = _audio_copy_filters(source) if video.has_audio else []
    report = _ffmpeg(source, "-threads", "2", *_input(clip), "-filter_complex", ";".join(filters),
                     "-map", "[out]", "-map", "0:a?", "-c:v", "libx264", "-threads:v", "2",
                     "-crf", "0", "-g", "1", "-preset", "veryfast", "-fps_mode", "cfr", "-r", str(fps),
                     "-pix_fmt", "yuv420p", "-c:a", "copy", *copy_filters, "-movflags", "+faststart",
                     "-fs", str(_MAX_OUTPUT), str(target), "-map", "[expected]",
                     "-fps_mode", "passthrough", "-f", "framehash", "-hash", "sha256", "-")
    if target.stat().st_size >= _MAX_OUTPUT:
        raise HTTPException(413, "无损合成结果超过 1 GiB，请缩小镜头分辨率或时长")
    return [line.split(",")[5].strip() for line in report.splitlines() if line.startswith("0,")]


def replace(source: Path, clip: Path, target: Path, start: int, end: int, fit: str,
            progress: Callable[[float], None] = lambda _: None) -> tuple[Video, dict]:
    video = inspect(source)
    check_range(video, start, end)
    patch = inspect(clip)
    # 等比放大后再居中裁切。限制极端宽高比导致的中间画布内存占用。
    if (video.width * patch.height > 8192 * patch.width or video.height * patch.width > 8192 * patch.height):
        raise HTTPException(422, "片段宽高比与原版相差过大，请先裁切到接近原版的画幅")
    if patch.fps != video.fps:
        raise HTTPException(422, f"片段帧率为 {patch.fps}，请提供与原版相同的 {video.fps} fps 视频")
    extra = patch.frames - (end - start)
    if not 0 <= extra <= (MAX_TRIM if fit == "trim_tail" else 0):
        raise HTTPException(422, f"选区需要 {end - start} 帧，片段有 {patch.frames} 帧。"
                                 f"仅在允许裁尾时可多出 1 至 {MAX_TRIM} 帧")
    progress(0.25)
    expected = _encode(source, clip, target, video, start, end)
    progress(0.6)
    if inspect(target) != video:
        raise HTTPException(422, "合成结果的画幅、色彩标签、帧数、帧率或音轨发生变化，未保存")
    before, original_audio = _hashes(source)
    progress(0.8)
    after, new_audio = _hashes(target)
    if (len(before) != video.frames or len(after) != video.frames or after[start:end] != expected
            or before[:start] != after[:start] or before[end:] != after[end:] or original_audio != new_audio):
        raise HTTPException(422, "逐帧或原音轨校验失败，未保存")
    changed = sum(a != b for a, b in zip(before, after, strict=True))
    if not changed:
        raise HTTPException(422, "替换后没有任何画面变化，未创建重复版本")
    return video, {"retained_frames": video.frames - (end - start), "changed_frames": changed,
                   "trimmed_frames": extra, "replacement_frames": patch.frames,
                   "replacement_width": patch.width, "replacement_height": patch.height,
                   "retained_sha256": hashlib.sha256("".join(before[:start] + before[end:]).encode()).hexdigest(),
                   "audio_sha256": original_audio if video.has_audio else None}
