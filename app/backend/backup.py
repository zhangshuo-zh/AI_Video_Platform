"""备份、校验与恢复（W18）。

    python backup.py create [输出目录]
    python backup.py verify <备份目录>
    python backup.py restore <备份目录> --yes

为什么不是 cp -r data：
- 库开着 WAL，直接拷 .db 会漏掉还在 -wal 里的已提交数据；
  这里用 SQLite 自己的 backup() 取一份一致的快照。
- 工作区是一个 Git 仓库、jobs 下是日志与产物、files 下是定妆图；
  v2 同时收录质检模型、模型配置、待导入与未应用文件，核对全部文件内容。

恢复是破坏性动作：必须显式 `--yes`，已有库时先完成可校验的安全副本
`data/restore-safety-<时间>/`，出问题还能回来。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
import threading
from contextlib import closing
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import backup_files as payload
import config
from backup_files import plain as _plain, sha256 as _sha256
from config import DB_PATH, FILES_DIR, JOBS_DIR, WORKSPACE_DIR

MANIFEST = "manifest.json"


def _layout(version: int = 2) -> dict[str, Path]:
    parts = {"files": FILES_DIR, "workspace": WORKSPACE_DIR, "jobs": JOBS_DIR}
    if version == 2:
        # 切到独立数据库时，绝不默认回写安装目录下的质检模型。
        qc = DB_PATH.parent / "shot_qc"
        if os.environ.get("FASTVIDEO_SHOT_DETAIL_DIR", "").strip():
            qc = config.SHOT_DETAIL_DIR
        parts.update({
            "shot_qc": qc,
            "inbox": FILES_DIR.parent / "inbox",
            "unapplied": WORKSPACE_DIR.parent / "unapplied",
            "training-cloud.json": DB_PATH.parent / "training-cloud.json",
            "gemini-models.json": DB_PATH.with_name(f".{DB_PATH.name}.gemini-models.json"),
        })
    return parts


def _table_counts(db: sqlite3.Connection) -> dict[str, int]:
    names = db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    return {name: db.execute('SELECT count(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
            for name, in names}


def _schema_version(path: Path) -> int:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        return int(conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0)


def create(out_dir: str | Path | None = None) -> Path:
    """SQLite 在线只读快照。文件树需要静默写入窗口，先核源摘要，副本复验后才发布。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = Path(out_dir) if out_dir else DB_PATH.parent / "backups" / stamp
    if target.is_symlink() or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
        raise RuntimeError("备份目录已有内容，请使用新目录")
    parts = _layout()
    payload.validate_layout(target, DB_PATH, parts)
    if not _plain(DB_PATH) or (out_dir is None and target.parent.is_symlink()):
        raise RuntimeError("源数据库缺失、存在链接或备份目录异常")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".copy-") as temporary:
        stage = Path(temporary) / "snapshot"
        stage.mkdir(mode=0o700)
        db_copy = stage / "platform.db"
        with (
            closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(db_copy)) as dest,
        ):
            src.backup(dest, pages=200)
        with _offline_db(db_copy) as db:
            version = int(db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0)
            tables = _table_counts(db)
        with (stage / payload.INDEX).open("xb") as index:
            counts, digest = payload.fingerprint(parts, source=True, output=index)
        for name, path in parts.items():
            payload.copy_part(name, path, stage / name)
        manifest = {
            "format_version": 2,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "schema_version": version,
            "table_counts": tables,
            "db_sha256": _sha256(db_copy),
            "db_bytes": db_copy.stat().st_size,
            "payload_sha256": digest,
            "file_counts": {name: counts[name] for name in payload.CORE},
            "extra_counts": {k: n for k, n in counts.items() if k not in payload.CORE},
            "source": {"db": str(DB_PATH), **{k: str(v) for k, v in parts.items()}},
        }
        (stage / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        verify(stage)
        stage.rename(target)
    return target


def _offline_db(path: Path):
    if any(
        Path(str(path) + ext).exists() and Path(str(path) + ext).stat().st_size
        for ext in ("-wal", "-journal")
    ):
        raise RuntimeError("备份含未合并的数据库日志，请核对原始快照")
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True))


def _verified_count(folder: Path) -> int:
    """清单中的空目录也必须真实存在，否则恢复会在覆盖库之后才发现缺件。"""
    if folder.is_symlink() or not folder.is_dir():
        raise RuntimeError("备份缺少必需目录，或目录为链接")
    count = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_file(follow_symlinks=False):
                count += 1
            elif entry.is_dir(follow_symlinks=False):
                count += _verified_count(Path(entry.path))
            else:
                raise RuntimeError("备份含链接或特殊文件，无法恢复")
    return count


def _check_parts(parts: dict[str, Path], manifest: dict, version: int) -> dict:
    if version == 2:
        all_counts, digest = payload.fingerprint(parts)
        counts = {k: all_counts[k] for k in payload.CORE}
        extra = {k: n for k, n in all_counts.items() if k not in payload.CORE}
        if extra != manifest.get("extra_counts") or digest != manifest.get("payload_sha256"):
            raise RuntimeError("文件路径、内容或模型配置与清单不符")
    else:
        counts = {name: _verified_count(path) for name, path in parts.items()}
    if counts != manifest.get("file_counts"):
        raise RuntimeError("文件数量与清单不符")
    return counts


def verify(target: str | Path) -> dict:
    """校验备份完整性。返回一份可打印的报告；任何一项不过就抛 RuntimeError。"""
    root = Path(target)
    if root.is_symlink() or not _plain(root / MANIFEST) or (root / MANIFEST).stat().st_size > 65536:
        raise RuntimeError(f"不是备份目录（缺 {MANIFEST}）：{root}")
    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    db = root / "platform.db"
    if not isinstance(manifest, dict) or not _plain(db):
        raise RuntimeError("备份里没有 platform.db")
    fmt = manifest.get("format_version", 1)
    index = root / payload.INDEX
    if type(fmt) is not int or fmt not in (1, 2):
        raise RuntimeError("不支持的备份格式")
    if fmt == 1 and (index.exists() or index.is_symlink() or "payload_sha256" in manifest):
        raise RuntimeError("备份清单版本缺失或不符")
    if fmt == 2 and (not _plain(index) or _sha256(index) != manifest.get("payload_sha256")
                     or db.stat().st_size != manifest.get("db_bytes")):
        raise RuntimeError("文件清单缺失、损坏或数据库大小不符")
    if _sha256(db) != manifest.get("db_sha256"):
        raise RuntimeError("platform.db 的 sha256 与清单不符（文件被改过或拷坏了）")

    with _offline_db(db) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("PRAGMA integrity_check 没有返回 ok")
        foreign = conn.execute("PRAGMA foreign_key_check").fetchall()
        if foreign:
            raise RuntimeError(f"外键检查有 {len(foreign)} 条不一致")
        if fmt == 2 and _table_counts(conn) != manifest.get("table_counts"):
            raise RuntimeError("数据库表或行数与清单不符")
        version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    if int(version or 0) != int(manifest.get("schema_version") or 0):
        raise RuntimeError("schema_version 与清单不符")

    counts = _check_parts({k: root / k for k in _layout(fmt)}, manifest, fmt)
    # 整站套件附带匹配版本的程序和用量记录。仅核验，不自动执行或覆盖正在运行的程序。
    site = root / "site"
    if "site_sha256" in manifest or site.exists() or site.is_symlink():
        if fmt != 2 or payload.fingerprint({"site": site})[1] != manifest.get("site_sha256"):
            raise RuntimeError("配套程序或用量记录与清单不符")
    return {
        "format_version": fmt,
        "manifest": manifest,
        "counts": counts,
        "schema_version": version,
        "foreign_keys": "ok",
        "integrity": "ok",
    }


def restore(target: str | Path, yes: bool = False) -> Path | None:
    """仅离线使用。真正空白的目标无安全副本，存在残留文件却无库时拒绝覆盖。"""
    if not yes:
        raise RuntimeError("恢复会覆盖当前 data/，确认后加 --yes")
    root = Path(target)
    report = verify(root)
    manifest = report["manifest"]
    version = report["format_version"]
    parts = _layout(version)
    payload.validate_layout(root, DB_PATH, _layout())
    default = (config.BASE_DIR / "data").resolve()
    if DB_PATH.parent.resolve() != default and any(
        p.resolve().is_relative_to(default) for p in parts.values()
    ):
        raise RuntimeError("独立数据库不能混用安装目录的现役文件，请同时设置隔离目录")
    safety = None
    if DB_PATH.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        safety = create(DB_PATH.parent / f"restore-safety-{stamp}")
    elif (any(Path(str(DB_PATH) + ext).exists() for ext in payload.SIDECARS)
          or any(p.exists() and (not p.is_dir() or any(p.iterdir())) for p in _layout().values())):
        raise RuntimeError("目标无主库但存在残留数据，请先独立保全或换空目录")

    payload.install(root, DB_PATH, parts, manifest["db_sha256"],
                    lambda staged: _check_parts(staged, manifest, version))
    return safety


# 设置页只处理本机管理目录的一级快照。没有路径输入、原件下载或在线覆盖入口。
_SNAPSHOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_backup_lock = threading.Lock()


def _locations():
    base = DB_PATH.parent / "backups"
    if base.is_symlink():
        raise RuntimeError("备份根目录为链接，无法从页面读取")
    if base.is_dir():
        yield from ((p, False) for p in base.iterdir())
    yield from ((p, True) for p in DB_PATH.parent.glob("restore-safety-*"))


def _snapshot_row(folder: Path, safety: bool) -> dict | None:
    if not _SNAPSHOT_NAME.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
        return None
    database = folder / "platform.db"
    full = _plain(folder / MANIFEST)
    checksum = _plain(folder / "SHA256SUMS") or _plain(folder / "核验.json")
    usable = _plain(database)
    if not (usable or full or checksum):
        return None
    kind = "full" if full else "database" if checksum else "unknown"
    return {
        "id": ("safety." if safety else "local.") + folder.name,
        "name": folder.name,
        "kind": kind,
        "safety": safety,
        "db_bytes": database.stat().st_size if usable else None,
        "modified": datetime.fromtimestamp(folder.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "can_verify": usable and kind != "unknown",
    }


def inventory() -> dict:
    items = []
    skipped = 0
    for path, safety in _locations():
        try:
            row = _snapshot_row(path, safety)
        except OSError:
            skipped += 1
            continue
        if row:
            items.append(row)
    items.sort(key=lambda x: (x["modified"], x["id"]), reverse=True)
    return {
        "items": items,
        "skipped": skipped,
        "schema_version": _schema_version(DB_PATH),
        "live_bytes": DB_PATH.stat().st_size,
        "free_bytes": shutil.disk_usage(DB_PATH.parent).free,
    }


def _check_database_digest(folder: Path, database: Path) -> None:
    """兼容已归档的核验回执。若两种清单共存，任意一份损坏都拒绝。"""
    expected = []
    for name in ("SHA256SUMS", "核验.json"):
        file = folder / name
        if not file.exists() and not file.is_symlink():
            continue
        if not _plain(file) or file.stat().st_size > 4096:
            raise ValueError("校验文件异常")
        text = file.read_text(encoding="utf-8")
        if name == "核验.json":
            record = json.loads(text)
            if not isinstance(record, dict) or not isinstance(record.get("sha256"), str):
                raise ValueError("核验记录缺少数据库摘要")
            expected.append(record["sha256"])
        else:
            fields = text.split()
            if len(fields) != 2 or fields[1] not in ("platform.db", "*platform.db"):
                raise ValueError("校验清单异常")
            expected.append(fields[0])
    if not expected or set(expected) != {_sha256(database)}:
        raise RuntimeError("数据库摘要不匹配")


def verify_managed(key: str) -> dict:
    origin, _, name = key.partition(".")
    if origin not in ("local", "safety") or not _SNAPSHOT_NAME.fullmatch(name):
        raise ValueError("无效编号")
    safety = origin == "safety"
    if safety and not name.startswith("restore-safety-"):
        raise ValueError("无效编号")
    base = DB_PATH.parent if safety else DB_PATH.parent / "backups"
    if base.is_symlink():
        raise ValueError("不能使用链接")
    folder = base / name
    row = _snapshot_row(folder, safety)
    if not row or not row["can_verify"]:
        raise ValueError("找不到可验证的快照")
    if row["kind"] == "full":
        report = verify(folder)
        counts = report["counts"]
        version = report["schema_version"]
    else:
        database = folder / "platform.db"
        _check_database_digest(folder, database)
        with _offline_db(database) as db:
            if (
                db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise RuntimeError("数据库一致性检查失败")
            version = db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        counts = None
    return {
        "id": key,
        "kind": row["kind"],
        "counts": counts,
        "format_version": report["format_version"] if row["kind"] == "full" else None,
        "schema_version": int(version),
        "current_version": _schema_version(DB_PATH),
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def snapshot_database() -> dict:
    """只备份数据库。写到私有临时目录，校验通过后再发布到同卷。"""
    base = DB_PATH.parent / "backups"
    if base.is_symlink() or not _backup_lock.acquire(blocking=False):
        raise RuntimeError("无法创建快照")
    try:
        base.mkdir(parents=True, mode=0o700, exist_ok=True)
        if shutil.disk_usage(base).free < DB_PATH.stat().st_size + 64 * 1024**2:
            raise RuntimeError("可用空间不足")
        name = datetime.now().strftime("settings-db-%Y%m%d-%H%M%S-%f")
        with tempfile.TemporaryDirectory(prefix=".copy-", dir=base) as temporary:
            temp = Path(temporary) / name
            temp.mkdir(mode=0o700)
            db = temp / "platform.db"
            with (
                closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(db)) as dest,
            ):
                src.backup(dest, pages=200)
            with _offline_db(db) as copy:
                if (
                    copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                    or copy.execute("PRAGMA foreign_key_check").fetchone()
                ):
                    raise RuntimeError("数据库校验失败")
            checksum = _sha256(db)
            (temp / "SHA256SUMS").write_text(checksum + "  platform.db\n", encoding="utf-8")
            temp.rename(base / name)
        return {"id": "local." + name}
    finally:
        _backup_lock.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="平台数据备份与恢复")
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create", help="做一份完整备份")
    p_create.add_argument("out", nargs="?", help="输出目录；默认 data/backups/<时间>")
    p_verify = sub.add_parser("verify", help="校验一份备份")
    p_verify.add_argument("path")
    p_restore = sub.add_parser("restore", help="恢复一份备份（覆盖 data/）")
    p_restore.add_argument("path")
    p_restore.add_argument("--yes", action="store_true", help="确认覆盖当前数据")
    args = parser.parse_args(argv)

    try:
        if args.command == "create":
            target = create(args.out)
            print(f"备份完成：{target}")
            print(f"  库 {target / 'platform.db'}")
            return 0
        if args.command == "verify":
            report = verify(args.path)
            print(
                f"备份可用：schema {report['schema_version']}，"
                f"integrity {report['integrity']}，外键 {report['foreign_keys']}"
            )
            print(f"  文件：{report['counts']}")
            print("  逐文件 SHA-256 通过" if report["format_version"] == 2 else "  旧版仅检查文件数量")
            if "site_sha256" in report["manifest"]:
                print("  配套程序和用量记录已核对，需另行部署 site 目录")
            return 0
        safety = restore(args.path, args.yes)
        print(f"已恢复数据：{args.path}")
        if (Path(args.path) / "site").exists():
            print("配套 site 目录须另行部署，本次未覆盖程序及授权文件。")
        print(f"恢复前的数据另存：{safety}" if safety else "空白目标，无旧数据需备份")
        return 0
    except (RuntimeError, sqlite3.Error, OSError, ValueError, TypeError) as exc:
        print(f"失败：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
