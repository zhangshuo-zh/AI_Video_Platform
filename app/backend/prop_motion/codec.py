"""Isolate PyAV from OpenCV (the two wheels can bundle different FFmpeg versions)."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

import av
import numpy as np

from . import raster

MAX_FRAMES = 121
MAX_PIXELS = 72_000_000


def decode(folder):
    path = folder / "input.mp4"
    with path.open("rb") as source, (folder / "frames.rgb").open("wb") as dest:
        if source.read(12)[4:8] != b"ftyp":
            raise ValueError("请选择 H.264 编码的 MP4")
        source.seek(0)
        # Only a file-like local source, forced MOV demuxer, no external data references.
        with av.open(
            source, format="mov", options={"enable_drefs": "0", "protocol_whitelist": "file"}
        ) as video:
            if len(video.streams.video) != 1:
                raise ValueError("短片应恰有一条视频流")
            stream = video.streams.video[0]
            w, h = stream.width, stream.height
            fps = stream.average_rate
            if stream.codec_context.name != "h264" or not fps or not 4 <= fps <= 60:
                raise ValueError("需要 4 至 60 fps 的 H.264 恒定帧率短片")
            if (
                min(w, h) < 64
                or max(w, h) > 1280
                or w * h > 921600
                or w % 2
                or h % 2
                or stream.frames > MAX_FRAMES
                or stream.frames * w * h > MAX_PIXELS
            ):
                raise ValueError("请裁成 720p 以内的短片，至多 121 帧、累计 7200 万像素")
            stream.codec_context.thread_count = 2
            decoder = raster.Decoder()
            first = None
            count = 0
            for frame in video.decode(stream):
                count += 1
                if count > MAX_FRAMES or count * w * h > MAX_PIXELS:
                    raise ValueError("短片帧数或像素总量超限，请缩短片段")
                if (
                    (frame.width, frame.height) != (w, h)
                    or frame.pts is None
                    or getattr(frame, "rotation", False)
                ):
                    raise ValueError("请先固定分辨率、旋转方向与时间戳")
                if first is None:
                    first = frame.pts
                if abs(float((frame.pts - first) * stream.time_base * fps) - (count - 1)) > 0.15:
                    raise ValueError("请先转为恒定帧率，不能跳过缺帧")
                dest.write(decoder.unpack(frame))
            if count < 2 or (stream.frames and count != stream.frames):
                raise ValueError("视频帧不完整")
            meta = dict(
                width=w,
                height=h,
                count=count,
                rate=str(fps),
                fps=float(fps),
                raster=decoder.receipt(),
                audio=bool(video.streams.audio),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            (folder / "meta.json").write_text(json.dumps(meta))


def encode(folder, keys=("fixed", "review")):
    meta = json.loads((folder / "meta.json").read_text())
    w, h, n, rate = meta["width"], meta["height"], meta["count"], Fraction(meta["rate"])
    for key in keys:
        source = folder / (key + ".rgb")
        if source.stat().st_size != 3 * w * h * n:
            raise ValueError("逐帧输出尺寸不符")
        with av.open(
            str(folder / (key + ".mp4")), "w", options={"movflags": "+faststart"}
        ) as output:
            stream = output.add_stream("libx264", rate=rate)
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            stream.options = {"crf": "15", "preset": "veryfast", "threads": "2"}
            frames = np.memmap(source, dtype="uint8", mode="r", shape=(n, h, w, 3))
            for index, array in enumerate(frames):
                frame = av.VideoFrame.from_ndarray(array, format="rgb24")
                frame.pts = index
                frame.time_base = 1 / rate
                for packet in stream.encode(frame):
                    output.mux(packet)
            for packet in stream.encode():
                output.mux(packet)
        with av.open(str(folder / (key + ".mp4"))) as result:
            stored = result.streams.video[0]
            if (stored.width, stored.height, stored.frames, stored.average_rate) != (w, h, n, rate):
                raise ValueError("复核视频与原片时基或尺寸不同")


if __name__ == "__main__":
    try:
        {"decode": decode, "encode": encode, "candidate": lambda d: encode(d, ("fixed",))}[
            sys.argv[1]
        ](Path(sys.argv[2]))
    except ValueError as exc:
        if type(exc) is ValueError:
            print(str(exc))
        else:
            print("无法解码或编码视频，请检查 MP4 内容和运行环境")
        raise SystemExit(2) from None
