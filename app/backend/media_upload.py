"""媒体上传共用的有界顺序拷贝。在读流时校验上限并计算原件摘要。"""
import hashlib
from pathlib import Path

from fastapi import HTTPException, UploadFile

MAX_VIDEO = 128 * 1024**2


class MediaCopy:
    """同时支持 wave.open 按段消费和整件媒体落盘，源流无需 seek。"""

    def __init__(self, source, target, limit: int, limit_message: str):
        self.source = source
        self.target = target
        self.limit = limit
        self.limit_message = limit_message
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, size=-1):
        chunk = self.source.read(min(size, 256 * 1024) if size >= 0 else 256 * 1024)
        self.size += len(chunk)
        if self.size > self.limit:
            raise HTTPException(413, self.limit_message)
        self.target.write(chunk)
        self.digest.update(chunk)
        return chunk

    def finish(self, expected: int | None) -> None:
        while self.read():
            pass
        if not self.size or self.size != expected:
            raise ValueError("上传内容不完整")


def save_upload(upload: UploadFile, destination: Path, limit: int, limit_message: str) -> str:
    if upload.size is None or not 0 < upload.size <= limit:
        raise HTTPException(413, limit_message)
    with destination.open("xb") as target:
        stream = MediaCopy(upload.file, target, limit, limit_message)
        try:
            stream.finish(upload.size)
        except ValueError as exc:
            raise HTTPException(422, "上传内容不完整，请重新选择文件") from exc
        return stream.digest.hexdigest()
