"""Local read-only budget sampler. Only --record writes private aggregate state."""
import argparse
import datetime as dt
import fcntl
import hashlib
import re
import time
import json
import os
import shutil
import stat
import statistics
import subprocess
import tempfile
from pathlib import Path

GB = 10**9
REVIEW = {"deliverables": 90, ".out": 30}
LIMITS = {"deliverables": (20, 25), "app/backend/data/backups": (12, 16),
          ".out": (4, 6), "evidence": (3, 5)}
LABELS = ("交付", "备份", "测试", "外置验收")
STATE = Path.home() / ".local/state/avp-space-budget"


def measure(path, device, groups=None):
    """Count allocated blocks once per inode per category, never follow links."""
    if path.resolve() != path:
        raise ValueError("监测路径含链接")
    seen = set()

    def scan(fd, top):
        total = 0
        if os.fstat(fd).st_dev != device:
            raise ValueError("跨卷扫描，本次不记账")
        with os.scandir(fd) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                name = top or entry.name
                if groups is not None:
                    group = groups.setdefault(name, [0, False])
                    group[0] = max(group[0], info.st_mtime)
                    if (entry.name.casefold() in {"keep", ".keep", "keep_tmp", ".git"}
                            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                        group[1] = True
                if stat.S_ISDIR(info.st_mode):
                    total += visit(entry.name, fd, name)
                elif stat.S_ISREG(info.st_mode) and info.st_ino not in seen:
                    total += info.st_blocks * 512
                    seen.add(info.st_ino)
        return total

    def visit(name, parent=None, top=None):
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            return scan(fd, top)
        finally:
            os.close(fd)

    return visit(path)


def private_bytes(path, limit):
    if path.resolve() != path:
        raise ValueError("拒绝状态链接")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        check_private(info)
        if info.st_size > limit:
            raise ValueError("状态文件过大")
        data = src.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("状态文件发生变化")
        return data


def archive_status(home, device):
    try:
        home.lstat()
    except FileNotFoundError:
        return {"allocated": 0, "complete": 0, "incomplete": 0}
    size = measure(home, device)
    good = bad = 0
    for batch in home.iterdir():
        if batch.is_symlink() or not batch.is_dir():
            bad += 1
            continue
        try:
            expected = private_bytes(batch / "COMPLETE", 128).strip()
            actual = hashlib.sha256(private_bytes(batch / "catalog.json.gz", 64 * 1024**2))
            if expected == actual.hexdigest().encode("ascii"):
                good += 1
                continue
        except (OSError, ValueError):
            pass
        bad += 1
    return {"allocated": size, "complete": good, "incomplete": bad}


def backup_status(base):
    # No keys, repository contents, recovery operations or locks in this daily job.
    try:
        state = json.loads(private_bytes(base / "state.json", 1024**2))
        folder = base / "repository/snapshots"
        if folder.resolve() != folder:
            raise ValueError("恢复点目录含链接")
        ids = set()
        for p in folder.iterdir():
            if not re.fullmatch("[0-9a-f]{64}", p.name) or p.is_symlink() or not p.is_file():
                raise ValueError("未知恢复点")
            ids.add(p.name)
        now = dt.datetime.now(dt.timezone.utc)
        warnings = []
        for name, label, hours in (("backup", "备份", 36), ("audit", "巡检", 12), ("drill", "演练", 192)):
            entry = state[name]
            at = dt.datetime.fromisoformat(entry["success"]["at"])
            age = (now - at).total_seconds()
            if (entry["state"] != "ok" or not 0 <= age <= hours * 3600
                    or (name != "audit" and entry["success"]["id"] not in ids)):
                warnings.append(label + "需复核")
        return {"snapshots": len(ids), "warnings": warnings,
                "set": snapshot_key(ids)}
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return {"snapshots": None, "warnings": ["备份状态不可确认"]}


def snapshot_key(ids):
    return hashlib.sha256("".join(sorted(ids)).encode("ascii")).hexdigest()


def save_preview(report, day, state=STATE):
    kept, review = set(report["kept"]), set(report["review_only"])
    if (not kept or kept & review or not set(report["protected"]) <= kept
            or set(report["policy_candidates"]) - set(report["protected"]) != review
            or any(not re.fullmatch("[0-9a-f]{64}", key) for key in kept | review)):
        raise ValueError("预演摘要与保留清单不符")
    if state.resolve() != state or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise ValueError("需先建立私有监测目录")
    summary = {"set": snapshot_key(kept | review), "date": day.isoformat(), "review_only": len(review)}
    atomic_text(state / "preview.json", json.dumps(summary))


def preview_status(state, backup):
    path = state / "preview.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return "尚无预演摘要"
    try:
        info = json.loads(private_bytes(path, 4096))
        if backup["warnings"] or not backup.get("set") or info["set"] != backup["set"]:
            return "恢复点集合已变或无法确认，需重新预演"
        day = dt.date.fromisoformat(info["date"])
        count = info["review_only"]
        if type(count) is not int or not 0 <= count <= backup["snapshots"]:
            raise ValueError("候选数量无效")
        return f"{day} 预演有 {count} 个待人工复核，仅供历史参考"
    except (OSError, KeyError, ValueError, TypeError):
        return "预演摘要异常，需复核"


def daily_report(row, alerts):
    status = row["maintenance"]
    backup = status["backup"]
    arc = status["archive"]
    lines = ["# 视频平台空间日报 · " + row["date"], "",
             f"数据卷可用 {row['free'] / GB:.2f} GB，三类合计 {row['total'] / GB:.2f} GB。",
             "目录按分配块统计，APFS 共享可能重复计入。预警不会触发删除。", "",
             "| 分类 | 当前 GB | 目标 GB | 预警 GB |", "| --- | ---: | ---: | ---: |"]
    for label, (name, (goal, limit)) in zip(LABELS, LIMITS.items()):
        lines.append(f"| {label} | {row['allocated'][name] / GB:.2f} | {goal} | {limit} |")
    lines.extend(["", "## 本次建议", ""])
    lines.extend("- " + alert for alert in alerts)
    for key, days in REVIEW.items():
        summary = status[key]
        lines.append(f"- {key} 有 {summary['aged']} 组超过 {days} 天未更新，另有 "
                     f"{summary['protected']} 组特殊保护。仅核对用途和引用，保留全部原件。")
        for group in summary["review_groups"]:
            # Only plain text inside a code span, never embed paths into shell/HTML.
            safe = json.dumps(group, ensure_ascii=False).replace(chr(96), "？")
            lines.append("  - `" + safe + "`")
    lines.extend([f"- 同盘归档单列 {arc['allocated'] / GB:.2f} GB，清单摘要匹配 {arc['complete']} 组，"
                  f"需核对 {arc['incomplete']} 组。未重新逐件校验。",
                  f"- 自动恢复点数量 {backup['snapshots'] if backup['snapshots'] is not None else '未知'}。"
                  + status["preview"] + "。",
                  "- 成功验收在所属工作树回收临时缓存，失败默认留七天。日报不跨会话清理。",
                  "- 历史整理和备份轮换需另行授权及复验。"])
    return "\n".join(lines) + "\n"


def atomic_text(path, body):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def sample(root, evidence):
    if root.resolve() != root or not (root / "app/backend/backup.py").is_file():
        raise ValueError("请指定平台根目录")
    device = root.stat().st_dev
    sizes, maintenance = {}, {}
    for name, days in REVIEW.items():
        groups = {}
        sizes[name] = measure(root / name, device, groups)
        cutoff = time.time() - days * 86400
        due = sorted(k for k, (t, keep) in groups.items() if t < cutoff and not keep)
        maintenance[name] = {"aged": len(due), "review_groups": due,
                             "protected": sum(keep for _, keep in groups.values())}
    backups = "app/backend/data/backups"
    sizes[backups] = measure(root / backups, device)
    maintenance["backup"] = backup_status(root / backups / ".automatic-v1")
    maintenance["archive"] = archive_status(evidence.parent / "avp-archives", device)
    try:
        evidence.lstat()
    except FileNotFoundError:
        sizes["evidence"] = 0
    else:
        sizes["evidence"] = measure(evidence, root.stat().st_dev)
    return {"date": dt.date.today().isoformat(), "allocated": sizes, "maintenance": maintenance,
            "total": sum(sizes.values()) - sizes["evidence"],
            "free": shutil.disk_usage(root).free}


def assess(row, series):
    alerts = []
    for label, (name, (_, limit)) in zip(LABELS, LIMITS.items()):
        if row["allocated"][name] >= limit * GB:
            alerts.append(label + "达到预警线")
    if row["total"] >= 40 * GB:
        alerts.append("三类合计达到 40 GB")
    if row["free"] < 50 * GB:
        alerts.append("余量低于 50 GB，建议延后非必要压测")
    elif row["free"] < 80 * GB:
        alerts.append("余量低于 80 GB，建议整理")
    elif row["free"] < 100 * GB:
        alerts.append("余量低于 100 GB，建议增加检查频率")
    today = dt.date.fromisoformat(row["date"])
    days = [str(today - dt.timedelta(days=i)) for i in range(13, -1, -1)]
    if all(day in series for day in days):
        values = [series[day]["total"] for day in days]
        growth = statistics.median(y - x for x, y in zip(values, values[1:]))
        row["median_daily_change"] = growth
        if 0 < 40 * GB - row["total"] <= 14 * growth:
            alerts.append("预计两周内达到 40 GB")
    return alerts


def check_private(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("状态文件应为私有独立普通文件")


def record(root, evidence, state, notify=False):
    if state.resolve() != state or state.is_relative_to(root) or state.is_relative_to(evidence):
        raise ValueError("状态目录必须独立且不含链接")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.resolve() != state or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise ValueError("需要本人私有状态目录")
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(state / "lock", flags, 0o600), "r+") as lock:
        check_private(os.fstat(lock.fileno()))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = state / "budget.json"
        previous = {}
        if target.is_symlink():
            raise ValueError("历史文件不能为链接")
        if target.exists():
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8") as src:
                check_private(os.fstat(fd))
                previous = json.load(src)
            if previous["root"] != str(root) or previous["evidence"] != str(evidence):
                raise ValueError("监测范围改变，请分开记录")
        row = sample(root, evidence)
        history = previous.get("history", {})
        history[row["date"]] = row
        history = {day: history[day] for day in sorted(history)[-90:]}
        alerts = list(assess(row, history))
        details = row["maintenance"]
        details["preview"] = preview_status(state, details["backup"])
        alerts.extend(details["backup"]["warnings"])
        if details["archive"]["incomplete"]:
            alerts.append("归档清单需复核")
        data = {"root": str(root), "evidence": str(evidence), "history": history,
                "alerts": alerts, "notified": previous.get("notified", []) if alerts else []}
        if notify and alerts and alerts != data["notified"]:
            command = 'display notification "' + "，".join(alerts) + '" with title "视频平台空间预警"'
            try:
                subprocess.run(["/usr/bin/osascript", "-e", command], check=True, timeout=10)
                data["notified"] = alerts
            except (OSError, subprocess.SubprocessError):
                data["notification_failed"] = True
        atomic_text(target, json.dumps(data, ensure_ascii=False, indent=2))
        atomic_text(state / "latest.md", daily_report(row, alerts))
        return row, alerts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--notify", action="store_true")
    args = parser.parse_args()
    root = args.root.absolute()
    evidence = Path.home() / ".local/state/avp-evidence"
    if args.record:
        row, alerts = record(root, evidence, STATE, args.notify)
    else:
        if args.notify:
            parser.error("--notify requires --record")
        row = sample(root, evidence)
        alerts = assess(row, {})
    print(json.dumps({"sample": row, "alerts": alerts}, ensure_ascii=False))


if __name__ == "__main__":
    main()
