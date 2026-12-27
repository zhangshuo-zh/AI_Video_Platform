"""按帧界校验闭合的 H.264 镜头。只读包与时间戳，不解码或重新压制已有画面。"""
from __future__ import annotations

import hashlib
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from composition import aac
from config import FFPROBE_BIN

Execute = Callable[[list[str], str], str]


class UnsafeCut(ValueError):
    """无法证明可以无损复用，改用本次冻结时间线全量渲染。"""


@dataclass(frozen=True)
class PacketIndex:
    codec: str
    video: list[str]
    audio: str | None
    short_aac_tail: bool = False


@dataclass
class _AACClock:
    """只保留上一包，首包可有预卷，末包可能带填充或已扣除填充。"""
    count: int = 0
    last: str = ""
    uneven: bool = False

    def add(self, line: str) -> None:
        # 收到下一包才知道上一包处于中间。compact 最后一个字段后可能直接换行。
        if self.count >= 2 and "|duration=1024|" not in self.last.rstrip("\n") + "|":
            self.uneven = True
        self.last = line
        self.count += 1

    def check(self, stream: dict[str, str]) -> None:
        if self.uneven and stream.get("time_base") == "1/" + stream.get("sample_rate", ""):
            raise UnsafeCut("AAC 中间包时长异常，按冻结时间线重新混音")


def check_audio_clock(path: Path) -> None:
    """正式整片的 AAC 包时长。仅查首条音轨的时间元数据，不读包负载或解码画面。"""
    cmd = [FFPROBE_BIN, "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
           "-select_streams", "a:0", "-show_entries", "packet=duration:stream=codec_name,time_base,sample_rate",
           "-of", "compact", str(path)]
    clock = _AACClock()
    stream = {}
    try:
        with tempfile.TemporaryFile() as out:
            subprocess.run(cmd, stdout=out, stderr=subprocess.DEVNULL, timeout=60, check=True)
            out.seek(0)
            for raw in out:
                line = raw.decode("utf-8", "replace")
                if line.startswith("packet|"):
                    clock.add(line)
                elif line.startswith("stream|"):
                    stream = dict(x.split("=", 1) for x in line.strip().split("|") if "=" in x)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UnsafeCut("无法核对成片 AAC 包时钟，请检查 FFprobe 和成片文件") from exc
    if not clock.count or stream.get("codec_name") != "aac" or not stream.get("sample_rate") or not stream.get("time_base"):
        raise UnsafeCut("未取得成片 AAC 采样率、时基或音频包")
    clock.check(stream)


def probe(path: Path, frames: list[int], fps: int, temp: Path, execute: Execute) -> PacketIndex:
    """逐镜摘要包含包顺序、相对展示时间和包内容，内存只保留一镜的时间戳。"""
    report = temp / (path.name + ".packets")
    execute([FFPROBE_BIN, "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
             "-show_data_hash", "sha256", "-show_entries",
             "stream=index,codec_name,time_base,sample_rate,extradata_hash:"
             "packet=stream_index,pts,dts,duration,flags,data_hash:packet_side_data=skip_samples,discard_padding",
             "-of", "compact", "-o", str(report), str(path)], "核验逐镜编码与时间戳")
    chunks: list[str] = []
    stamps: set[int] = set()
    video = hashlib.sha256()
    audio = hashlib.sha256()
    clock = _AACClock()
    audio_stream = {}
    codec = ""
    time_base = None
    unit = delay = count = start = 0
    with report.open(encoding="utf-8") as src:
        for line in src:
            if line.startswith("packet|stream_index=1|"):
                # 部分旧版 compact 在 side_data 后换行，不能漏算首尾包的负载摘要。
                if "|data_hash=SHA256:" not in line:
                    rest = next(src, "")
                    if not rest.startswith("|data_hash=SHA256:"):
                        raise UnsafeCut("音频包缺少内容摘要")
                    line = line.rstrip("\n") + rest
                clock.add(line)
                audio.update(line.encode())
                continue
            fields = dict(x.split("=", 1) for x in line.strip().split("|") if "=" in x)
            if line.startswith("stream|"):
                if fields.get("index") == "0" and fields["codec_name"] == "h264":
                    codec = fields["extradata_hash"]
                    time_base = Fraction(fields["time_base"])
                elif fields.get("index") == "1" and fields["codec_name"] == "aac":
                    audio_stream = fields
                    audio.update(line.encode())
                else:
                    raise UnsafeCut("轨道格式变化")
                continue
            if not line.startswith("packet|"):
                continue
            pts, dts, duration = (int(fields[key]) for key in ("pts", "dts", "duration"))
            if not count:
                unit, delay = duration, -dts
            if (fields["stream_index"] != "0" or unit <= 0 or duration != unit or pts % unit
                    or dts != count * unit - delay or len(chunks) >= len(frames)):
                raise UnsafeCut("帧数或解码时钟不连续")
            size = frames[len(chunks)]
            offset = pts // unit - start
            if count == start and (offset or "K" not in fields["flags"]):
                raise UnsafeCut("镜头起点不是独立关键帧")
            if offset < 0 or offset >= size or offset in stamps:
                raise UnsafeCut("存在跨切点引用或显示时间重叠")
            stamps.add(offset)
            video.update(f"{offset}:{fields['data_hash']}".encode())
            count += 1
            if count == start + size:
                chunks.append(video.hexdigest())
                start = count
                stamps.clear()
                video = hashlib.sha256()
    if not codec or not time_base or time_base * unit * fps != 1 or len(chunks) != len(frames):
        raise UnsafeCut("帧率或时长不匹配")
    clock.check(audio_stream)
    return PacketIndex(codec, chunks, audio.hexdigest() if clock.count else None,
                       aac.short_tail(clock.last, audio_stream))
