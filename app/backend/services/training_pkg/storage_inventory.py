"""管理员存储台。只读登记目录，不对磁盘或下载状态做推断。"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import config
import image_previews
import managed_storage as fs
import model_parts
import sysres
from repositories import training_storage as repo
from services.training_pkg import lora_training


def space():
    # 与运行监控共用缓存和口径，避免再遍历一次全站作业目录。
    state = sysres.snapshot(can_clear=True)
    return dict(
        disk=state["disk"],
        cache=state["cache"],
        floor=config.DISK_MIN_FREE_GB * 1024**3,
        thumbnails=image_previews.preview_cache(),
    )


def references(project):
    rows = []
    for asset in repo.reference_files(project):
        files = []
        for ref in asset.pop("refs"):
            if not ref.startswith(f"{asset['id']}/"):
                continue
            try:
                size = fs.identity(fs.checked(config.FILES_DIR, ref))[2]
            except (ValueError, RuntimeError, OSError):
                size = None
            files.append(dict(name=Path(ref).name, bytes=size))
        if files:
            rows.append(dict(**asset, files=files))
    return rows


_EXTENSIONS = fs.WEIGHT_SUFFIXES | {".bin"}
_SCAN_LIMIT = 12000


def weights(project):
    """限制扫描量和深度，按设备、inode 去重。仅展示配置根目录内的相对名。"""
    _, _, bases, loras = lora_training.runtime()
    versions = {r["file"]: r for r in repo.library(project)} if project is not None else {}
    rows = []
    seen = set()
    sources = []
    for kind, root in [("lora", loras), ("base", bases), ("download", model_parts.root())]:
        count = 0
        source: dict = dict(kind=kind, status="ok", skipped=0)
        sources.append(source)
        if root.is_symlink() or not root.is_dir():
            source["status"] = "unavailable"
            continue

        def scan_error(_err, current=source):
            current["status"] = "partial"

        try:
            for path, dirs, names, fd in os.fwalk(root, follow_symlinks=False, onerror=scan_error):
                rel = Path(path).relative_to(root)
                depth = 0 if kind == "download" else 4
                count += len(dirs) + len(names)
                if len(rel.parts) >= depth:
                    if dirs and depth:
                        source["status"] = "partial"
                    dirs.clear()
                else:
                    dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for name in sorted(names)[: max(0, _SCAN_LIMIT - count + len(names))]:
                    if name.startswith(".") or Path(name).suffix.lower() not in _EXTENSIONS:
                        continue
                    try:
                        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    except OSError:
                        scan_error(None)
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        source["skipped"] += 1
                        continue
                    identity = (info.st_dev, info.st_ino)
                    if identity in seen:
                        source["skipped"] += 1
                        continue
                    seen.add(identity)
                    label = str(rel / name)
                    version = versions.get(label) if kind == "lora" else None
                    rows.append(
                        dict(
                            kind=kind,
                            name=label,
                            bytes=info.st_size,
                            modified=info.st_mtime_ns // 10**9,
                            version=version,
                        )
                    )
                if count >= _SCAN_LIMIT:
                    source["status"] = "partial"
                    break
        except OSError:
            scan_error(None)
    return dict(items=sorted(rows, key=lambda r: -r["bytes"]), sources=sources)
