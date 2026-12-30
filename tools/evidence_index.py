"""Read-only SHA-256 inventory for local deliverables and .out (POSIX, Python 3.9+)."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time


REVIEW_DAYS = {".out": 30, "deliverables": 90}
UNKNOWN = "未知"
SCHEMA = "avp-evidence-v1"
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
DIRECTORY = READ | os.O_DIRECTORY
MODELS = {".safetensors", ".gguf", ".ckpt", ".pth", ".pt", ".onnx", ".bin", ".mlmodel", ".tflite"}
REPORTS = {".md", ".html", ".htm", ".pdf", ".csv", ".json", ".jsonl", ".xlsx", ".docx", ".txt"}
MEDIA = {
    ".mov", ".mkv", ".mp4", ".webm", ".avi", ".m4v", ".gif", ".png", ".jpg", ".jpeg",
    ".webp", ".tif", ".tiff", ".avif", ".wav", ".mp3", ".m4a", ".flac", ".srt", ".ass",
}


@contextmanager
def open_directory(path: Path, forbidden=()):
    """Open each component relative to a pinned descriptor, including private output parents."""
    if ".." in path.parts:
        raise ValueError("路径不允许 ..")
    fd = os.open("/", DIRECTORY)
    try:
        for component in path.absolute().parts[1:]:
            child = os.open(component, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
            meta = os.fstat(fd)
            if (meta.st_dev, meta.st_ino) in forbidden:
                raise ValueError("索引文件必须位于扫描目录外")
        yield fd
    finally:
        os.close(fd)


def signature(meta):
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns


def file_digest(parent: int, name: str, expected) -> str:
    digest = hashlib.sha256()
    fd = os.open(name, READ, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        if signature(os.fstat(fd)) != signature(expected):
            raise ValueError("读取前文件已变化，请在目录静止时重试")
        while block := stream.read(1024 * 1024):
            digest.update(block)
        if signature(os.fstat(fd)) != signature(expected):
            raise ValueError("读取中文件已变化，请在目录静止时重试")
    return digest.hexdigest()


def classify(path: Path) -> tuple[str, bool]:
    """Conservative name hints only. Never parse or publish the evidence itself."""
    suffix = path.suffix.lower()
    parts = {part.casefold() for part in path.parts}
    if suffix in MODELS or parts & {"model", "models", "weights", "checkpoints", "模型", "权重"}:
        return "模型或权重", True
    if suffix in REPORTS or any(mark in path.name.casefold() for mark in ("报告", "report", "验收")):
        return "报告或记录", True
    if suffix in MEDIA or any(
        mark in part for part in parts for mark in ("final", "master", "正式", "成片", "交付")
    ):
        return "成品或媒体", True
    return ("交付附件" if path.parts[0] == "deliverables" else "实验或中间产物"), False


def walk(fd: int, path: Path, keep: bool, sources: dict, now: int):
    before = os.fstat(fd)
    names = sorted(os.listdir(fd))
    keep = keep or any(name.casefold() in {"keep", ".keep"} for name in names)
    for name in names:
        item = path / name
        meta = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(meta.st_mode):
            yield {"path": str(item), "kind": "directory"}
            child = os.open(name, DIRECTORY, dir_fd=fd)
            try:
                if signature(os.fstat(child)) != signature(meta):
                    raise ValueError("子目录已变化，请在目录静止时重试")
                yield from walk(child, item, keep, sources, now)
            finally:
                os.close(child)
        elif stat.S_ISREG(meta.st_mode):
            root = item.parts[0]
            task = item.parts[1] if len(item.parts) > 2 else UNKNOWN
            source = "/".join(item.parts[:2])
            purpose, protected = classify(item)
            age = max(0, (now - meta.st_mtime_ns) // 86_400_000_000_000)
            retention = "KEEP" if keep else "长期保留" if protected else "保留"
            if not keep and not protected and age >= REVIEW_DAYS[root]:
                retention = "建议人工复核"
            yield {
                "path": str(item), "kind": "file", "bytes": meta.st_size,
                "mtime_ns": meta.st_mtime_ns, "sha256": file_digest(fd, name, meta),
                "task": task, "commit": sources.get(source, UNKNOWN), "purpose": purpose,
                "retention": retention, "hard_links": meta.st_nlink,
            }
        else:
            kind = "symlink" if stat.S_ISLNK(meta.st_mode) else "special"
            yield {"path": str(item), "kind": kind, "retention": "跳过并保留"}
    if signature(os.fstat(fd)) != signature(before):
        raise ValueError("扫描中目录已变化，请在目录静止时重试")


def fingerprint(entries):
    return {
        row["path"]: [row["kind"], row.get("bytes"), row.get("sha256")]
        for row in entries
    }


def tree_digest(items: dict) -> str:
    payload = json.dumps(items, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def inventory(roots: list[Path], sources: dict, large_mib: int):
    entries = []
    identities = set()
    scanned = {}
    now = time.time_ns()
    for root in sorted(roots):
        if root.name not in REVIEW_DAYS or root.name in scanned:
            raise ValueError("仅支持 deliverables 和 .out 各一个")
        with open_directory(root, identities) as fd:
            meta = os.fstat(fd)
            identities.add((meta.st_dev, meta.st_ino))
            scanned[root.name] = REVIEW_DAYS[root.name]
            entries.extend(walk(fd, Path(root.name), False, sources, now))
    items = fingerprint(entries)
    if sources.keys() - items.keys():
        raise ValueError("--source 未匹配扫描到的任务")
    groups = defaultdict(list)
    files = [row for row in entries if row["kind"] == "file"]
    for row in files:
        if row["bytes"] >= large_mib * 1024**2:
            groups[row["bytes"], row["sha256"]].append(row["path"])
    duplicates = [
        {"bytes_each": size, "sha256": digest, "paths": paths}
        for (size, digest), paths in sorted(groups.items(), reverse=True) if len(paths) > 1
    ]
    return {
        "schema": SCHEMA, "scanned_at_ns": now, "review_days": scanned,
        "large_mib": large_mib, "tree_sha256": tree_digest(items),
        "summary": {
            "files": len(files), "logical_bytes": sum(row["bytes"] for row in files),
            "directories": sum(row["kind"] == "directory" for row in entries),
            "skipped": sum(row["kind"] in {"special", "symlink"} for row in entries),
            "review": sum(row["retention"] == "建议人工复核" for row in files),
            "duplicate_groups": len(duplicates),
        },
        "entries": entries, "duplicates": duplicates,
    }, identities


def compare(report: dict, previous: Path) -> dict:
    with open_directory(previous.parent) as parent:
        fd = os.open(previous.name, READ, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                raise ValueError("旧索引须为本人私有普通文件")
            old = json.load(stream)
    if old["schema"] != SCHEMA or old["review_days"].keys() != report["review_days"].keys():
        raise ValueError("旧索引格式或扫描范围不同")
    before, after = fingerprint(old["entries"]), fingerprint(report["entries"])
    if len(before) != len(old["entries"]) or old["tree_sha256"] != tree_digest(before):
        raise ValueError("旧索引清单校验失败")
    return {
        "previous_tree_sha256": old["tree_sha256"],
        "added": sorted(after.keys() - before.keys()),
        "missing": sorted(before.keys() - after.keys()),
        "changed": sorted(p for p in before.keys() & after.keys() if before[p] != after[p]),
    }


def write_report(output: Path, report: dict, identities: set):
    with open_directory(output.parent, identities) as parent:
        meta = os.fstat(parent)
        if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise ValueError("输出目录须为本人私有目录（0700）")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(output.name, flags, 0o600, dir_fd=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=True, indent=2)
            stream.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读成果索引。用途按路径推断，年龄仅供人工复核。")
    parser.add_argument("roots", type=Path, nargs="+", help="deliverables 或 .out 根目录")
    parser.add_argument("--source", action="append", default=[], help="根名/一级任务名=40位提交号，可重复")
    parser.add_argument("--large-mib", type=int, default=1, help="重复分组最小 MiB，默认 1")
    parser.add_argument("--previous", type=Path, help="比对旧索引的路径、类型、文件大小和摘要")
    parser.add_argument("--output", type=Path, help="私有目录中的新文件，省略则输出到标准输出")
    args = parser.parse_args(argv)
    sources = {}
    for source in args.source:
        task, _, commit = source.rpartition("=")
        if task in sources or task.count("/") != 1 or not re.fullmatch("[0-9a-fA-F]{40}", commit):
            parser.error("--source 须为唯一的 根名/任务名=40位提交号")
        sources[task] = commit.lower()
    if args.large_mib < 1:
        parser.error("--large-mib 须为正整数")
    try:
        report, identities = inventory(args.roots, sources, args.large_mib)
        if args.previous:
            report["comparison"] = compare(report, args.previous)
        if args.output:
            write_report(args.output, report, identities)
        else:
            print(json.dumps(report, ensure_ascii=True, indent=2))
    except OSError as exc:
        parser.error(f"文件访问失败（{exc.strerror}），检查权限、链接、输出是否已存在")
    except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
        parser.error("旧索引格式无效")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
