"""Mux a browser-rendered stereo mix with its picture-locked MP4."""
import shutil
import subprocess
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException, UploadFile
from composition.media_response import TemporaryMediaResponse
from starlette.responses import FileResponse

from config import FFMPEG_BIN

MAX_VIDEO = 128 * 1024**2
MAX_AUDIO = 48_000 * 4 * 120 + 1024


def _copy(upload: UploadFile, destination: Path, limit: int) -> None:
    if upload.size is None or not 0 < upload.size <= limit:
        raise HTTPException(413, "文件超过混合拟音预览大小限制")
    with destination.open("wb") as target:
        shutil.copyfileobj(upload.file, target, length=1024**2)


def mux(video: UploadFile, audio: UploadFile) -> FileResponse:
    ffmpeg = shutil.which(FFMPEG_BIN)
    if not ffmpeg:
        raise HTTPException(503, "服务端未安装 FFmpeg")
    with ExitStack() as lifetime:
        directory = Path(lifetime.enter_context(TemporaryDirectory(prefix="fv-foley-")))
        picture, sound, result = [directory / name for name in ("video.mp4", "mix.wav", "preview.mp4")]
        try:
            _copy(video, picture, MAX_VIDEO)
            _copy(audio, sound, MAX_AUDIO)
            subprocess.run([
                ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                "-f", "mov", "-i", str(picture), "-protocol_whitelist", "file",
                "-f", "wav", "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0",
                "-t", "120", "-shortest", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                "-movflags", "+faststart", str(result),
            ], capture_output=True, check=True, timeout=30)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(422, "无法合成预览，请核对 MP4 和 WAV") from exc
        return TemporaryMediaResponse(result, lifetime, media_type="video/mp4")
