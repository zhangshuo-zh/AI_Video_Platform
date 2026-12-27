"""登记镜头原件。上传与解码不占用 SQLite 写锁，发布前重查归属与镜头修订。"""
import errno
import hashlib
import os
import sqlite3
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException, UploadFile

import access
import imagetypes
import jobfiles
from composition import validators
from config import FFMPEG_BIN, JOBS_DIR
from media_upload import MAX_VIDEO, save_upload
from repositories.content import episodes, shots
from repositories.jobs import jobs as job_repo
from .local_results import register_local_result
from .source import shot_source_version

_DEMUXERS = {"png": "png_pipe", "jpg": "jpeg_pipe", "webp": "webp_pipe", "mp4": "mov"}


def _extension(file: UploadFile) -> str:
    head = file.file.read(32)
    file.file.seek(0)
    ext = imagetypes.sniff(head)
    if ext:
        return ext
    if head[4:8] == b"ftyp" and not imagetypes.is_heic(file.content_type or "", head):
        return "mp4"
    raise HTTPException(422, "请选择 PNG、JPEG、WebP 关键帧或 H.264 编码的 MP4 镜头")


def _validate(path: Path, ext: str) -> dict:
    demuxer = _DEMUXERS[ext]
    try:
        info = validators.inspect(path, demuxer=demuxer)
    except (validators.MediaInvalid, ValueError, OverflowError) as exc:
        raise HTTPException(422, "无法识别画面，请检查文件是否完整及服务器 ffprobe 配置") from exc
    if not info["width"] or not info["height"] or info["width"] * info["height"] > 8192 * 8192:
        raise HTTPException(422, "画面尺寸无效或超过 6710 万像素")
    if ext == "mp4":
        if info["video_codec"] != "h264" or not 100 <= (info["duration_ms"] or 0) <= 120_000:
            raise HTTPException(422, "请使用 0.1 至 120 秒、H.264 编码的 MP4 视频")
    # 仅对高清至 UHD 的 H.264 片段增加解码并行度。小片、图片、超大画面及低核设备仍限两线程。
    pixels = info["width"] * info["height"]
    threads = 4 if ext == "mp4" and 1280 * 720 <= pixels <= 3840 * 2160 and (os.cpu_count() or 0) >= 4 else 2
    # 仅检查容器不能发现只有头信息或途中损坏的画面。限制到已识别的本地格式，实际解码完整视频流。
    # null 不输出帧数据。让 communicate 随管道 EOF 唤醒，避免 POSIX 上带超时 wait 的退避轮询。
    try:
        subprocess.run([
            FFMPEG_BIN, "-nostdin", "-v", "error", "-xerror", "-abort_on", "empty_output",
            "-protocol_whitelist", "file", "-threads", str(threads), "-f", demuxer, "-i", str(path),
            "-map", "0:v:0", "-f", "null", "-",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=90)
    except FileNotFoundError as exc:
        raise HTTPException(503, "服务端未安装 FFmpeg") from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(422, "画面解码失败或超时，请核对文件后重试") from exc
    return {k: info[k] for k in ("width", "height", "duration_ms", "video_codec", "has_audio")}


def _verify_batch_original(job: sqlite3.Row, staged: Path, digest: str) -> None:
    """比较已存原件的实际内容。此时复用事务已结束，读取大文件不会占用写锁。"""
    try:
        original = jobfiles.artifact_at(job["result_paths_json"], 0)
        expected = JOBS_DIR.resolve() / str(job["id"]) / "outputs" / staged.name
        if original == expected and original.stat().st_size == staged.stat().st_size:
            with original.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                    return
    except OSError:
        pass
    raise HTTPException(409, "已导入的原件缺失或损坏，请在单镜工作台重新导入")


def import_shot_media(shot_id: int, file: UploadFile, revision: int, request_key: str | None, user, *,
                      expected_seq: int | None = None, expected_episode_id: int | None = None,
                      expected_episode_seq: int | None = None) -> dict:
    project = access.ensure_by("shot", shot_id, user, "write", "镜头")
    position = (expected_episode_id, expected_episode_seq, expected_seq)
    batch = any(value is not None for value in position)
    if batch and None in position:
        raise HTTPException(422, "批量匹配须同时提供分集 ID、集号和镜号")

    def checked_shot() -> sqlite3.Row:
        row = shots.get(shot_id)
        if row is None:
            raise HTTPException(404, "镜头不存在")
        if batch:
            episode = episodes.get(row["episode_id"])
            if episode is None or (row["episode_id"], episode["seq"], row["seq"]) != position:
                raise HTTPException(409, "集号或镜号已变化，请刷新后重新匹配")
        if row["revision"] != revision:
            raise HTTPException(409, "镜头已更新，请重新打开工作台核对后再导入")
        return row

    shot = checked_shot()
    source = shot_source_version(shot)
    key = f"shot-media:{user['id']}:{shot_id}:{request_key}" if request_key else None
    ext = _extension(file)
    video = ext == "mp4"
    if batch and not video:
        raise HTTPException(422, "批量匹配仅支持 H.264 编码的 MP4 视频")
    limit = MAX_VIDEO if video else imagetypes.MAX_IMAGE_BYTES
    try:
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".shot-media-", dir=JOBS_DIR) as folder:
            staged = Path(folder) / f"original.{ext}"
            digest = save_upload(file, staged, limit, f"文件过大，最大 {limit // 1024**2} MiB")
            name = Path((file.filename or "").replace("\\", "/")).name[:255]
            params = {**_validate(staged, ext), "filename": name, "sha256": digest,
                      "bytes": file.size, "shot_revision": revision}
            if batch:
                token = f"key:{request_key}" if request_key else f"file:{source}:{digest}"
                key = f"shot-batch:{user['id']}:{shot_id}:{token}"

            def validate() -> None:
                actor = access.recheck_permission(user["id"], "job:submit")
                current = access.ensure_by("shot", shot_id, actor, "write", "镜头")
                if project["id"] != current["id"]:
                    raise HTTPException(404, "镜头不存在")
                if shot_source_version(checked_shot()) != source:
                    raise HTTPException(409, "镜头已更新，请重新打开工作台核对后再导入")

            reused: sqlite3.Row | None = None

            def match_content(existing: sqlite3.Row | None) -> sqlite3.Row | None:
                nonlocal reused
                reused = existing or job_repo.batch_video_import(
                    shot_id=shot_id, uid=user["id"], source_version=source, sha256=digest,
                )
                return reused

            with register_local_result(
                project_id=project["id"], uid=user["id"], capability="video" if video else "image",
                staged=staged, params=params, key=key, episode_id=shot["episode_id"], shot_id=shot_id,
                source_version=source, validate=validate, match_content=match_content if batch else None,
            ) as job_id:
                pass
            if reused is not None:
                _verify_batch_original(reused, staged, digest)
            return {"job_id": job_id, "capability": "video" if video else "image", "reused": reused is not None}
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "磁盘空间不足，无法导入镜头素材") from exc
        raise HTTPException(500, "镜头素材写入失败，请检查作业目录") from exc
