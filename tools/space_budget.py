"""Local read-only budget sampler. Only --record writes private aggregate state."""
import argparse
import datetime as dt
import fcntl
import json
import os
import shutil
import stat
import statistics
import subprocess
import tempfile
from pathlib import Path

GB = 10**9
LIMITS = {"deliverables": (20, 25), "app/backend/data/backups": (12, 16),
          ".out": (4, 6), "evidence": (3, 5)}
LABELS = ("交付", "备份", "测试", "外置验收")
STATE = Path.home() / ".local/state/avp-space-budget"


def measure(path, device):
    """Count allocated blocks once per inode per category, never follow links."""
    if path.resolve() != path:
        raise ValueError("监测路径含链接")
    seen = set()

    def scan(fd):
        total = 0
        if os.fstat(fd).st_dev != device:
            raise ValueError("跨卷扫描，本次不记账")
        with os.scandir(fd) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    total += visit(entry.name, fd)
                elif stat.S_ISREG(info.st_mode) and info.st_ino not in seen:
                    total += info.st_blocks * 512
                    seen.add(info.st_ino)
        return total

    def visit(name, parent=None):
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            return scan(fd)
        finally:
            os.close(fd)

    return visit(path)


def sample(root, evidence):
    if root.resolve() != root or not (root / "app/backend/backup.py").is_file():
        raise ValueError("请指定平台根目录")
    sizes = {k: measure(root / k, root.stat().st_dev) for k in LIMITS if k != "evidence"}
    try:
        evidence.lstat()
    except FileNotFoundError:
        sizes["evidence"] = 0
    else:
        sizes["evidence"] = measure(evidence, root.stat().st_dev)
    return {"date": dt.date.today().isoformat(), "allocated": sizes,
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
        alerts = assess(row, history)
        data = {"root": str(root), "evidence": str(evidence), "history": history,
                "alerts": alerts, "notified": previous.get("notified", []) if alerts else []}
        if notify and alerts and alerts != data["notified"]:
            command = 'display notification "' + "，".join(alerts) + '" with title "视频平台空间预警"'
            try:
                subprocess.run(["/usr/bin/osascript", "-e", command], check=True, timeout=10)
                data["notified"] = alerts
            except (OSError, subprocess.SubprocessError):
                data["notification_failed"] = True
        with tempfile.NamedTemporaryFile(dir=state, delete=False, mode="w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(f.name, target)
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
