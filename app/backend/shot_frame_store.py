"""首尾帧发布。先在文件库所在卷准备 PNG，在短写事务中发布，事务失败撤销新文件。"""
import hashlib
import os
import re
import uuid
from contextlib import ExitStack
from pathlib import Path

from fastapi import HTTPException

from config import FILES_DIR


def _sha256(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def publish_frame(staged: Path, project_id: int, rollback: ExitStack,
                  *, name: str | None = None) -> str:
    """调用方在事务提交后再执行 rollback.pop_all()。旧引用可能用于历史作业，永不复写。"""
    root = FILES_DIR.resolve()
    directory = root / "shots" / str(project_id)
    if directory.resolve() != directory:
        raise HTTPException(409, "镜头文件目录异常，已取消写入")
    directory.mkdir(parents=True, exist_ok=True)
    if name is not None and not re.fullmatch(r"[0-9a-f]{64}\.png", name):
        raise ValueError("无效的帧文件名")
    path = directory / (name or f"{uuid.uuid4().hex}.png")
    try:
        os.link(staged, path)
    except FileExistsError as exc:
        if (not name or path.is_symlink() or not path.is_file()
                or _sha256(path) != _sha256(staged)):
            raise HTTPException(409, "同名帧文件冲突，已取消写入") from exc
    else:
        rollback.callback(path.unlink, missing_ok=True)
    return path.relative_to(root).as_posix()
