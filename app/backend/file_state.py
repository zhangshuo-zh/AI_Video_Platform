"""跨越文件读取或外部工具调用时，比较同一份文件的身份与写入信息。"""
import hashlib
import os
import stat
from collections import OrderedDict
from pathlib import Path
from threading import Lock


def same_file_version(before: os.stat_result, after: os.stat_result) -> bool:
    """Git、媒体探测和缩略图读取可更新访问时间，不能因此误判内容有改动。"""
    return (os.path.samestat(before, after) and before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns)


_digests: OrderedDict[Path, tuple[os.stat_result, str]] = OrderedDict()
_lock = Lock()


def unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    return same_file_version(before, after) and before.st_ctime_ns == after.st_ctime_ns


def file_sha256(path: Path, *, verify: bool = False) -> str:
    """签字和取用强制读内容。列表只复用同一文件身份、大小和写入时间下的读数。"""
    before = path.stat()
    if not stat.S_ISREG(before.st_mode):
        raise OSError("需要普通文件")
    if not verify:
        with _lock:
            cached = _digests.get(path)
            if cached and unchanged(cached[0], before):
                _digests.move_to_end(path)
                return cached[1]
    with path.open("rb") as stream:
        if not unchanged(before, os.fstat(stream.fileno())):
            raise OSError("文件已被替换")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if not unchanged(before, os.fstat(stream.fileno())) or not unchanged(before, path.stat()):
            raise OSError("读取时文件已变化")
    with _lock:
        _digests[path] = before, digest
        _digests.move_to_end(path)
        if len(_digests) > 8192:
            _digests.popitem(last=False)
    return digest
