"""整站套件与隔离演练。只发布到本机私有备份目录，不接收恢复目标，不启动服务。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "app" / "backend"
sys.path.insert(0, str(BACKEND))
import backup  # noqa: E402
import backup_files as payload  # noqa: E402

CONNECTION = {"FASTVIDEO_DB": "platform.db", "FASTVIDEO_FILES": "files",
              "FASTVIDEO_WORKSPACE": "workspace", "FASTVIDEO_JOBS": "jobs",
              "FASTVIDEO_SHOT_DETAIL_DIR": "shot_qc", "FASTVIDEO_WORKER_STATE_DIR": "state"}


def read_only(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


SAMPLES = {"child_rss_peak_mb", "cpu_ms_since_last", "cpu_pct", "disk_free_gb",
           "load1", "load15", "load5", "rss_peak_mb"}


def _stable_values(table, columns, row):
    if table == "worker_node" and "resources_json" in columns:
        index = columns.index("resources_json")
        metrics = json.loads(row[index])
        # 只允许心跳刷新指定数值。硬件信息、字段缺失、额外字段及类型异常仍会被发现。
        for key in SAMPLES.intersection(metrics):
            if type(metrics[key]) in (int, float):
                metrics[key] = ("numeric",)
        row = (*row[:index], tuple(sorted(metrics.items())), *row[index + 1:])
    return row


def table_state(db, *, live=False):
    """按整行多重集比较。在线只比较稳定值，心跳与相应自增号另验单调性。"""
    snapshot = {}
    for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        table = '"' + name.replace('"', '""') + '"'
        cols = "*"
        if live and name in ("worker_node", "worker_state"):
            cols = ",".join('"' + r[1].replace('"', '""') + '"' for r in db.execute(
                f"PRAGMA table_info({table})") if r[1] != "heartbeat_at")
        if live and name == "sqlite_sequence":
            # worker_node 用 INSERT ... ON CONFLICT 写心跳，SQLite 每拍都会推进该表序号。
            cols = "name, CASE WHEN name='worker_node' THEN 0 ELSE seq END"
        cursor = db.execute(f"SELECT {cols} FROM {table}")
        columns = [column[0] for column in cursor.description]
        rows = [hashlib.sha256(repr(_stable_values(name, columns, row) if live else row).encode()).digest()
                for row in cursor]
        snapshot[name] = (len(rows), hashlib.sha256(b"".join(sorted(rows))).hexdigest())
    return snapshot


def idle_state(path, *, offline=False):
    with (backup._offline_db(path) if offline else read_only(path)) as db:
        db.execute("BEGIN")
        if db.execute("""SELECT 1 FROM job WHERE status NOT IN
                         ('succeeded','failed','cancelled','needs_attention') LIMIT 1""").fetchone():
            raise RuntimeError("存在活动作业，请在静默窗口制作备份")
        for table in ("pipeline_run", "season_run", "agent_run"):
            if db.execute(f"""SELECT 1 FROM {table} WHERE cancelled=0
                              AND paused=0 AND coalesce(finished_at,'')='' LIMIT 1""").fetchone():
                raise RuntimeError("仍有活动流程，请稍后操作")
        clock = {(table, key): when for table in ("worker_node", "worker_state")
                 for key, when in db.execute(f"SELECT id,heartbeat_at FROM {table}")}
        clock.update({("sequence", 0): seq for seq, in db.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='worker_node'")})
        return table_state(db, live=True), clock


def check_window(before, saved, after):
    if not before[0] == saved[0] == after[0]:
        changed = [t for t in set(before[0]) | set(saved[0]) | set(after[0])
                   if not before[0].get(t) == saved[0].get(t) == after[0].get(t)]
        raise RuntimeError(f"封存期间表数据变化，未发布：{sorted(changed)}")
    if (not before[1].keys() == saved[1].keys() == after[1].keys()
            or not all(before[1][k] <= saved[1][k] <= after[1][k] for k in before[1])):
        raise RuntimeError("心跳或 Worker 自增号异常，未发布")


def references(db, base: Path, *, inspect=None):
    """只查询明确的本地业务引用。不解引用库中的绝对路径，不把 JSON 文本尾部当路径。"""
    counts: dict[str, Counter] = {}
    gaps = []
    unique: dict[str, set] = {}

    def record(kind, folder, key, rel, index=0):
        if not rel:
            return
        # 定期巡检复用同一组业务引用，但可针对独立配置路径逐层检查，保留原版套件的口径。
        if inspect is not None:
            inspect(kind, folder, key, rel, index)
            return
        rel = rel.replace("\\", "/")
        path = Path(rel)
        if path.is_absolute() or ".." in path.parts or "\0" in rel:
            status = "unsafe"
        elif (base / folder / path).is_file():
            status = "present"
        else:
            status = "missing"
        counts.setdefault(kind, Counter())[status] += 1
        if status != "present":
            unique.setdefault(kind, set()).add(rel)
            gaps.append([kind, key, index, status])

    for key, log, outputs in db.execute("SELECT id,log_path,result_paths_json FROM job ORDER BY id"):
        record("logs", "jobs", key, log)
        for i, rel in enumerate(json.loads(outputs or "[]")):
            record("outputs", "jobs", key, rel, i)
    for table in ("asset", "asset_variant"):
        for key, refs in db.execute(f"SELECT id,ref_images FROM {table} ORDER BY id"):
            for i, rel in enumerate(json.loads(refs or "[]")):
                record(table, "files", key, rel, i)
    for table, field, folder in (("document", "rel_path", "workspace"),
                                 ("training_supplement", "ref", "files"),
                                 ("asset_generation_step", "imported_path", "files"),
                                 ("composition", "output_path", "jobs")):
        for key, rel in db.execute(f"SELECT rowid,{field} FROM {table} ORDER BY rowid"):
            record(table, folder, key, rel)
    sql = "SELECT source_id,path FROM image_reference_source WHERE source='job' ORDER BY 1,2"
    for key, rel in db.execute(sql):
        if rel and re.fullmatch(r"[0-9]+/[A-Za-z0-9_.-]+\.(?:png|jpe?g|webp)", rel, re.I):
            record("historical_inputs", "files", key, rel)
    return {"counts": counts, "unavailable_paths": {k: len(v) for k, v in unique.items()},
            "exceptions": gaps}


def code_files():
    # 读取当前工作树，包括未提交的源文件。Git 忽略的数据、凭据、虚拟环境均不入包。
    raw = subprocess.check_output([
        "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
        "app/backend", "app/frontend", "app/run.sh", "app/macos", "tools", "LICENSE", "README.md"
    ], cwd=ROOT)
    for name in sorted(set(os.fsdecode(raw).split("\0")) - {""}):
        path = ROOT / name
        if path.is_relative_to(BACKEND / "data") or any(x.startswith(".") for x in Path(name).parts):
            raise RuntimeError("程序清单含私有路径，请检查版本控制范围")
        if path.exists() or path.is_symlink():
            yield path, Path(name)
    for name in ("app/backend/backup.py", "app/run.sh", "app/frontend/index.html"):
        if not payload.plain(ROOT / name):
            raise RuntimeError("程序文件缺失")
    history = backup.DB_PATH.parent / "chatgpt"
    if history.is_symlink():
        raise RuntimeError("用量目录为链接")
    for path in sorted(history.glob("*.json")):
        if re.fullmatch(r"(usage|draft)-[0-9]+-[a-f0-9-]+\.json", path.name):
            yield path, Path("app/backend/data/chatgpt") / path.name


def copy_site(site: Path):
    site.mkdir(mode=0o700)
    source = {}
    for origin, rel in code_files():
        dest = site / rel
        if not payload.plain(origin) or origin.resolve() != origin:
            raise RuntimeError("程序或用量文件不是独立普通文件")
        source[rel] = payload.sha256(origin)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, dest, follow_symlinks=False)
        if not payload.plain(dest) or payload.sha256(dest) != source[rel]:
            raise RuntimeError("程序文件复制不一致")
    if source != {rel: payload.sha256(p) for p, rel in code_files()}:
        raise RuntimeError("封存期间程序或用量发生变化")
    if not all((site / p).is_file() for p in (
        "app/backend/backup_files.py", "app/backend/main.py", "app/backend/worker.py",
        "app/backend/requirements.txt", "app/run.sh", "app/frontend/index.html", "tools/site_recovery.py"
    )):
        raise RuntimeError("缺少启动或恢复文件")
    return {"program_files": sum(not p.is_relative_to("app/backend/data") for p in source),
            "usage_or_drafts": sum(p.is_relative_to("app/backend/data") for p in source)}


def create(*, base: Path | None = None):
    """手工备份沿用原路径。自动任务必须明确传入本轮私有暂存区。"""
    db = backup.DB_PATH
    if base is None:
        base = db.parent / "backups"
    if base.is_symlink():
        raise RuntimeError("备份目录为链接")
    before = idle_state(db)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if base.stat().st_mode & 0o077:
        raise RuntimeError("整站备份目录须仅本人可访问")
    with tempfile.TemporaryDirectory(dir=base, prefix=".site-") as tmp:
        root = backup.create(Path(tmp) / "full")
        site = root / "site"
        info = copy_site(site)
        with backup._offline_db(root / "platform.db") as snapshot:
            refs = references(snapshot, root)
        info["references"] = refs
        info["python"] = sys.version.split()[0]
        (site / "recovery.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
        manifest = root / backup.MANIFEST
        meta = json.loads(manifest.read_text())
        meta["site_sha256"] = payload.fingerprint({"site": site})[1]
        manifest.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        backup.verify(root)
        if payload.fingerprint(backup._layout(), source=True)[1] != meta["payload_sha256"]:
            raise RuntimeError("封存期间文件发生变化，未发布")
        check_window(before, idle_state(root / "platform.db", offline=True), idle_state(db))
        final = base / datetime.now().strftime("full-%Y%m%d-%H%M%S-%f")
        root.rename(final)
    print("整站套件", final)
    print("manifest_sha256", payload.sha256(final / backup.MANIFEST))
    print("在库引用核对", json.dumps(refs["counts"], sort_keys=True))
    if refs["exceptions"]:
        print("注意：快照前已有不可用的历史引用，详见私有目录 site/recovery.json")
    return final


def isolated_env(base: Path) -> dict[str, str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(base.parent), "PYTHONDONTWRITEBYTECODE": "1",
           "FASTVIDEO_AUTO_START_WORKER": "0", "FASTVIDEO_TEST_SKIP_ENV": "1"}
    for key, rel in CONNECTION.items():
        path = base / rel
        if not path.resolve().is_relative_to(base.resolve()):
            raise RuntimeError("隔离路径越界")
        env[key] = str(path)
    return env


def restore_isolated(source: Path, work: Path, label: str) -> Path:
    """目标仅来自 TemporaryDirectory。只执行本工具同版本的可信恢复程序。"""
    base = work / label / "app/backend/data"
    if (work.is_symlink() or not work.name.startswith("fv-dr-")
            or not base.resolve().is_relative_to(work.resolve())
            or base.resolve().is_relative_to(backup.DB_PATH.parent.resolve())
            or base.resolve().is_relative_to(source.resolve())):
        raise RuntimeError("拒绝在非隔离目录恢复")
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    subprocess.run([sys.executable, str(BACKEND / "backup.py"), "restore", str(source), "--yes"],
                   cwd=work, env=isolated_env(base), check=True, stdout=subprocess.DEVNULL)
    return base


def compare(root: Path, base: Path, expected: dict):
    if payload.sha256(base / "platform.db") != expected["db_sha256"]:
        raise RuntimeError("主库字节不一致")
    with (backup._offline_db(root / "platform.db") as original,
          backup._offline_db(base / "platform.db") as db):
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute(
                "PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("恢复后库完整性或外键异常")
        states = table_state(db)
        if states != table_state(original):
            raise RuntimeError("逐表逐行校验不一致")
        refs = references(db, base)
        if refs != references(original, root):
            raise RuntimeError("恢复前后业务引用不一致")
        if "site_sha256" in expected:
            recorded = json.loads((root / "site/recovery.json").read_text())
            if refs != recorded["references"]:
                raise RuntimeError("业务引用与封存时不一致")
    parts = {k: base / k for k in backup._layout()}
    parts["gemini-models.json"] = base / ".platform.db.gemini-models.json"
    counts, digest = payload.fingerprint(parts)
    if digest != expected["payload_sha256"]:
        raise RuntimeError("恢复后的文件路径、权限或内容不一致")
    print("比对通过", len(states), "表", sum(v[0] for v in states.values()), "行",
          sum(counts.values()), "个目录内文件，新增失效引用 0")


def drill(source: Path, *, scratch: Path | None = None):
    source = source.absolute()
    meta = backup.verify(source)["manifest"]
    if "site_sha256" not in meta:
        raise RuntimeError("需要整站套件，不能使用仅数据库或普通数据备份")
    with tempfile.TemporaryDirectory(prefix="fv-dr-", dir=scratch) as tmp:
        work = Path(tmp).resolve()
        start = monotonic()
        site = work / "copy"
        shutil.copytree(source / "site", site, symlinks=True)
        if payload.fingerprint({"site": site})[1] != meta["site_sha256"]:
            raise RuntimeError("配套程序复制不一致")
        base = restore_isolated(source, work, "copy")
        seconds = monotonic() - start
        if list(base.glob("restore-safety-*")):
            raise RuntimeError("空白恢复意外生成安全副本")
        compare(source, base, meta)
        print(f"第一轮 空目录恢复 {seconds:.2f}s", flush=True)

        with closing(sqlite3.connect(base / "platform.db")) as db, db:
            db.execute("CREATE TABLE dr_marker AS SELECT 1 AS id")
        marker = base / "files/.restore-probe"
        with marker.open("xb") as f:
            f.write(b"local-marker")
        start = monotonic()
        restore_isolated(source, work, "copy")
        seconds = monotonic() - start
        compare(source, base, meta)
        safety, = base.glob("restore-safety-*")
        safe_meta = backup.verify(safety)["manifest"]
        if marker.exists() or safe_meta["table_counts"].get("dr_marker") != 1:
            raise RuntimeError("覆盖或安全副本不完整")
        print(f"第二轮 带安全副本恢复 {seconds:.2f}s", flush=True)

        start = monotonic()
        rollback = restore_isolated(safety, work, "rollback")
        seconds = monotonic() - start
        compare(safety, rollback, safe_meta)
        if (rollback / "files/.restore-probe").read_bytes() != b"local-marker":
            raise RuntimeError("安全副本未找回标记")
        print(f"第三轮 安全副本回退 {seconds:.2f}s", flush=True)
    backup.verify(source)
    print("原始快照复验通过，隔离目录已回收")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True, dest="mode")
    modes.add_parser("create", help="静默窗口创建本机私有整站备份")
    modes.add_parser("drill", help="随机隔离目录内试恢复").add_argument("source", type=Path)
    args = parser.parse_args()
    if args.mode == "create":
        create()
    else:
        drill(args.source)


if __name__ == "__main__":
    main()
