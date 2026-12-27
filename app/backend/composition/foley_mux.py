"""Mux a browser-rendered stereo mix with its picture-locked MP4."""
import shutil
import subprocess
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException, UploadFile
from composition.aac import AAC_ENCODER
from composition.media_response import TemporaryMediaResponse
from starlette.responses import FileResponse

from config import FFMPEG_BIN
from media_upload import MAX_VIDEO, save_upload

MAX_AUDIO = 48_000 * 4 * 120 + 1024


def mux(video: UploadFile, audio: UploadFile) -> FileResponse:
    ffmpeg = shutil.which(FFMPEG_BIN)
    if not ffmpeg:
        raise HTTPException(503, "服务端未安装 FFmpeg")
    with ExitStack() as lifetime:
        directory = Path(lifetime.enter_context(TemporaryDirectory(prefix="fv-foley-")))
        picture, sound, result = [directory / name for name in ("video.mp4", "mix.wav", "preview.mp4")]
        try:
            save_upload(video, picture, MAX_VIDEO, "文件超过混合拟音预览大小限制")
            save_upload(audio, sound, MAX_AUDIO, "文件超过混合拟音预览大小限制")
            subprocess.run([
                ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                "-f", "mov", "-i", str(picture), "-protocol_whitelist", "file",
                "-f", "wav", "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0",
                "-t", "120", "-shortest", "-c:v", "copy", *AAC_ENCODER, "-b:a", "256k",
                "-movflags", "+faststart", str(result),
            ], capture_output=True, check=True, timeout=30)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(422, "无法合成预览，请核对 MP4 和 WAV") from exc
        return TemporaryMediaResponse(result, lifetime, media_type="video/mp4")
