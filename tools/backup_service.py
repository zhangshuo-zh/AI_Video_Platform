"""本机灾备任务。tick 只巡检、备份和隔离恢复，完全没有上传路径。"""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timedelta
import html
import io
import json
import os
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import backup_vault as v
else:
    import backup_vault as v


LABEL = "local.fastvideo.recovery"
NAMES = {"audit": "历史引用巡检", "backup": "加密备份", "drill": "隔离恢复演练"}


def periods(now: datetime) -> dict[str, str]:
    """按本地日历判定最近应执行的窗口，休眠跨过多个周期时只追补最近一次。"""
    backup_day = (now - timedelta(hours=3, minutes=15)).date()
    week_day = (now - timedelta(hours=4, minutes=15)).date()
    audit = now - timedelta(minutes=15)
    return {"audit": f"{audit.date()}-{audit.hour // 6}",
            "backup": str(backup_day), "drill": str(week_day - timedelta(days=(week_day.weekday() + 1) % 7))}


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def plist():
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/env", "-i", *[k+"="+val for k, val in v.environment().items()],
                             sys.executable, "-B", "-E", "-s", str(Path(__file__).resolve()), "tick"],
        "WorkingDirectory": str(v.site.ROOT), "RunAtLoad": True,
        "StartCalendarInterval": [{"Minute": 15}, {"Minute": 45}],
        "ProcessType": "Background", "LowPriorityIO": True, "Nice": 12, "Umask": 0o077,
    })


def dashboard(folder, info):
    """无脚本本地状态页。不给页面任何写入、恢复或密钥入口。"""
    entries = []
    for key, name in NAMES.items():
        event = info.get(key, {})
        latest = event.get("success", {})
        status = {"ok": "通过", "failed": "失败，稍后重试", "busy": "队列忙，延期",
                  "running": "执行中", "alert": "发现新缺件"}.get(event.get("state"), "等待首次运行")
        if key == "audit":
            detail = f"已知 {latest.get('known','—')} 条 · 基线外 {latest.get('extra','—')} 条"
        elif key == "backup":
            detail = f"恢复点 {latest.get('id','—')[:12]} · {latest.get('files','—')} 个文件"
        else:
            detail = f"恢复点 {latest.get('id','—')[:12]} · {latest.get('rounds','—')} 轮"
        entries.append(f"<section><strong>{name}</strong><b>{status}</b><p>{html.escape(detail)}</p>"
                       f"<small>上次完成　{html.escape(latest.get('at','—'))}</small></section>")
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>本机灾备状态</title><style>body{{background:#0c2023;color:#e4f2ef;font:16px/1.7 system-ui;
max-width:780px;margin:6vh auto;padding:0 5%}}section{{border:1px solid #355155;border-radius:16px;
padding:20px 24px;margin:14px 0;background:#142d30}}strong{{font-size:20px}}b{{color:#ffd69a;float:right}}
small{{color:#b3cdca}}a{{color:#77e1c6}}p{{margin:.4em 0}}@media(max-width:480px){{b{{display:block;float:none}}}}</style>
<h1>本机灾备状态</h1><p>最近检查　{html.escape(info['checked'])}　·　手动刷新查看近况</p>
{''.join(entries)}<p>每天 03:15 备份，每 6 小时巡检。周日 04:15 演练。仅在本机执行。</p>
<p><a href="state.json">执行记录</a>　<a href="audit.json">异常编号与变化</a></p>
<small>若最近检查超过一小时，请检查电脑休眠、当前用户登录和 LaunchAgent 状态。此页不监控云端。</small></html>"""
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as f:
        f.write(page)
    Path(f.name).replace(folder / "status.html")


def audit(vault):
    record = vault.base / "audit.json"
    baseline = vault.trusted_baseline()
    old = v.read_json(record) if record.exists() else {}
    current = v.patrol.live()
    diff = v.patrol.compare(current, baseline, old.get("current", baseline))
    v.write_json(record, {"time": stamp(), "current": current, **diff})
    return {"present": sum(group.get("present", 0) for group in current["counts"].values()),
            "known": diff["known"], "extra": len(diff["outside_baseline"]),
            "new": len(diff["new"]), "closed": len(diff["no_longer_missing"]),
            "paths": current["unavailable_paths"]}


def execute(vault, name, state):
    if name == "audit":
        return audit(vault)
    v.site.idle_state(v.site.backup.DB_PATH)
    if name == "backup":
        return vault.capture()
    item = state.get("backup", {}).get("success")
    if not item:
        raise v.Failure("没有已验恢复点")
    return vault.drill(item)


def run(vault, action, now=None):
    path = vault.base / "state.json"
    state = v.read_json(path) if path.exists() else {}
    state["checked"] = stamp()
    due = periods(now or datetime.now())
    result = 0
    for key in NAMES:
        entry = state.setdefault(key, {})
        if action == "tick":
            if entry.get("period") == due[key] and entry.get("state") in {"ok", "alert"}:
                continue
        elif key != action:
            continue
        start = time.monotonic()
        entry.update(state="running", attempt=stamp())
        v.write_json(path, state)
        dashboard(vault.base, state)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                receipt = execute(vault, key, state)
            entry.update(state="alert" if receipt.get("extra") or receipt.get("new") else "ok",
                         period=due[key], success={**receipt, "at": stamp()})
            entry.pop("error", None)
        except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError,
                sqlite3.Error, subprocess.SubprocessError) as exc:
            busy = str(exc) in ("存在活动作业，请在静默窗口制作备份", "仍有活动流程，请稍后操作")
            message = str(exc) if busy or isinstance(exc, v.Failure) else type(exc).__name__
            entry.update(state="busy" if busy else "failed", error=message)
            result = 1
        event = {k: entry[k] for k in ("state", "attempt", "error") if k in entry}
        event.update(action=key, seconds=round(time.monotonic() - start, 2))
        state["events"] = [*state.get("events", []), event][-120:]
        v.write_json(path, state)
        print(json.dumps({**event, "latest": entry.get("success")}, ensure_ascii=False), flush=True)
    v.write_json(path, state)
    dashboard(vault.base, state)
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    init = sub.add_parser("init", help="从指定的已验收套件建立固定基线和独立密钥")
    init.add_argument("source", type=Path)
    init.add_argument("--sha256", required=True)
    for key in (*NAMES, "tick", "status", "plist"):
        sub.add_parser(key)
    args = parser.parse_args()
    if args.action == "plist":
        sys.stdout.buffer.write(plist())
        return 0
    vault = v.Vault()
    if args.action == "status":
        state = v.read_json(vault.base / "state.json")
        print(json.dumps({k: val for k, val in state.items() if k != "events"}, ensure_ascii=False))
        return 0
    if v.site.backup.DB_PATH != v.DATA / "platform.db" or any(
        v.site.backup._layout()[key] != v.DATA / key for key in ("files", "jobs", "workspace", "shot_qc")
    ):
        raise v.Failure("本机计划只适用于默认数据目录")
    with vault.lock():
        if args.action == "init":
            vault.initialize(args.source.absolute(), args.sha256)
            print("本机加密仓库和巡检基线已初始化")
            return 0
        if not vault.config.exists():
            raise v.Failure("请先初始化仓库")
        return run(vault, args.action)


if __name__ == "__main__":
    sys.exit(main())
