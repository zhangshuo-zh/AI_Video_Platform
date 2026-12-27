"""备份 v2 文件清单与离线切换。清单只作比对，绝不拿清单里的路径作读写目标。"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO, Callable

INDEX = "payload.jsonl"
CORE = ("files", "workspace", "jobs")
CONFIGS = ("training-cloud.json", "gemini-models.json")
SIDECARS = ("-wal", "-shm", "-journal")


def sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def plain(path: Path) -> bool:
    return not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1


def fingerprint(parts: dict[str, Path], *, source: bool = False,
                output: BinaryIO | None = None) -> tuple[dict[str, int], str]:
    """流式摘要包含目录、路径、文件长度和字节摘要，固定顺序和 UTF-8 编码。"""
    counts: dict[str, int] = {}
    digest = hashlib.sha256()

    def add(*row):
        line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        digest.update(line)
        if output is not None:
            output.write(line)

    def walk(folder: Path, name: str) -> int:
        add("dir", name)
        count = 0
        for path in sorted(folder.iterdir(), key=lambda p: p.name):
            child = name + "/" + path.name
            if path.is_symlink():
                raise RuntimeError(f"备份目录含链接：{child}")
            if path.is_dir():
                count += walk(path, child)
            elif plain(path):
                add("file", child, path.stat().st_size, sha256(path), path.stat().st_mode & 0o777)
                count += 1
            else:
                raise RuntimeError(f"备份目录含硬链接或特殊文件：{child}")
        return count

    for name, path in sorted(parts.items()):
        if path.is_symlink():
            raise RuntimeError("备份目录或配置为链接")
        if name in CONFIGS:
            if not path.exists():
                add("absent", name)
            elif plain(path):
                add("file", name, path.stat().st_size, sha256(path), path.stat().st_mode & 0o777)
            else:
                raise RuntimeError("模型配置不是独立普通文件")
        elif source and not path.exists():
            # 首次使用前允许没有对应的源目录，快照中一律显式创建空目录。
            add("dir", name)
            counts[name] = 0
        elif path.is_dir():
            counts[name] = walk(path, name)
        else:
            raise RuntimeError(f"备份缺少必需目录：{name}")
    return counts, digest.hexdigest()


def validate_layout(root: Path, database: Path, parts: dict[str, Path]) -> None:
    """禁止递归复制、目标互相包含，或替换数据库日志对应的路径。"""
    paths = [root, database, *parts.values(), *(Path(str(database) + s) for s in SIDECARS)]
    resolved: list[Path] = []
    for path in paths:
        real = path.resolve()
        if path.is_symlink() or any(real.is_relative_to(p) or p.is_relative_to(real) for p in resolved):
            raise RuntimeError("来源与目标目录重叠或存在链接")
        resolved.append(real)


def copy_part(name: str, src: Path, dst: Path) -> None:
    if src.is_symlink():
        raise RuntimeError("不可从链接复制")
    if name in CONFIGS:
        if src.exists():
            if not plain(src):
                raise RuntimeError("模型配置不是独立普通文件")
            shutil.copy2(src, dst, follow_symlinks=False)
    elif src.exists():
        # 复制期间新出现的链接留给复验拒绝，不解引用到目录外。
        shutil.copytree(src, dst, symlinks=True)
    else:
        dst.mkdir(mode=0o700)


def _switch(changes: list[tuple[Path, Path | None, Path]]) -> None:
    """各路径同卷重命名。普通 I/O 异常按相反顺序回滚，断电仍需安全副本。"""
    with ExitStack() as undo:
        for dest, new, old in changes:
            if dest.exists():
                dest.rename(old)
                undo.callback(old.rename, dest)
            if new is not None:
                new.rename(dest)
                undo.callback(dest.rename, new)
        undo.pop_all()


def install(root: Path, database: Path, parts: dict[str, Path], db_digest: str,
            check: Callable[[dict[str, Path]], object]) -> None:
    """复制和校验全部完成后才动原件。旧库和 sidecar 最后一起切换。"""
    with ExitStack() as stack:
        def temporary(dst: Path) -> Path:
            dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            return Path(stack.enter_context(tempfile.TemporaryDirectory(
                dir=dst.parent, prefix=".restore-")))

        changes: list[tuple[Path, Path | None, Path]] = []
        staged = {}
        for name, dst in parts.items():
            temp = temporary(dst)
            new = temp / "new"
            copy_part(name, root / name, new)
            staged[name] = new
            changes.append((dst, new if new.exists() else None, temp / "old"))
        check(staged)
        temp = temporary(database)
        new = temp / "new"
        shutil.copy2(root / "platform.db", new, follow_symlinks=False)
        if not plain(new) or sha256(new) != db_digest:
            raise RuntimeError("暂存数据库校验失败，未覆盖原件")
        for suffix in SIDECARS:
            changes.append((Path(str(database) + suffix), None, temp / ("old" + suffix)))
        changes.append((database, new, temp / "old"))
        _switch(changes)
