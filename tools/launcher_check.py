"""Run a bounded, isolated platform service soak test. No production DB or GPU required."""

from pathlib import Path
import json
import os
import shutil
import tempfile
import secrets
import socket
import subprocess
import sys
import time
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "app/backend"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestPlatform:
    """A separate interpreter environment, checkout path, database, HOME and runtime."""

    def __init__(self, folder):
        self.root = folder.resolve()
        self.app = self.root / "独立平台 测试" / "app"
        self.backend = self.app / "backend"
        self.state = self.backend / "data"
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}/"
        self.pid = self.state / "run/api.pid"
        self.stamp = self.state / "run/api.birth"
        self.home = self.root / "home"
        self.home.mkdir()
        self.app.mkdir(parents=True)
        shutil.copy2(ROOT / "app/run.sh", self.app / "run.sh")
        ignore = shutil.ignore_patterns(
            "data", ".venv", ".*", "__pycache__", "*.pyc", "*.db", "*.sqlite*"
        )
        shutil.copytree(BASE, self.backend, ignore=ignore)
        shutil.copytree(
            ROOT / "app/frontend",
            self.app / "frontend",
            ignore=shutil.ignore_patterns(".*"),
        )
        if not (BASE / ".venv/.requirements.sha256").is_file():
            raise RuntimeError("请先准备本机后端虚拟环境")
        if sys.platform == "darwin":
            subprocess.run(
                ["/bin/cp", "-cR", (BASE / ".venv").resolve(), self.backend / ".venv"],
                check=True,
            )
        else:
            shutil.copytree(
                (BASE / ".venv").resolve(), self.backend / ".venv", symlinks=True
            )
        self.env = dict(
            PATH=os.environ["PATH"],
            LANG=os.environ.get("LANG") or "en_US.UTF-8",
            HOME=str(self.home),
            FASTVIDEO_PORT=str(self.port),
            FASTVIDEO_HOST="127.0.0.1",
            FASTVIDEO_ADMIN_PASSWORD=secrets.token_urlsafe(22),
            FASTVIDEO_ALLOW_MOCK="1",
            FASTVIDEO_WORKER_STATE_DIR=str(self.state),
            FASTVIDEO_DB=str(self.state / "platform.db"),
            FASTVIDEO_WORKSPACE=str(self.state / "workspace"),
            FASTVIDEO_FILES=str(self.state / "files"),
            FASTVIDEO_JOBS=str(self.state / "jobs"),
            PYTHONDONTWRITEBYTECODE="1",
            UV_OFFLINE="1",
            PIP_NO_INDEX="1",
        )

    def control(self, *args, ok=True, **overrides):
        proc = subprocess.run(
            [str(self.app / "run.sh"), "control", *args],
            env={**self.env, **overrides},
            cwd=self.root,
            text=True,
            capture_output=True,
            check=False,
            timeout=120,
        )
        if proc.returncode != int(not ok):
            raise AssertionError(
                (args, proc.returncode, proc.stdout[:450], proc.stderr[:440])
            )
        return json.loads(proc.stdout)

    def worker(self):
        with closing(
            sqlite3.connect(
                (self.state / "platform.db").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            workers = db.execute(
                "SELECT pid FROM worker_node WHERE heartbeat_at >= datetime('now','localtime','-20 seconds')"
            ).fetchall()
        if len(workers) != 1:
            raise AssertionError("活跃 Worker 数量不是 1")
        pid = workers[0][0]
        if not (self.state / "run/workers" / f"{pid}.pid").is_file():
            raise AssertionError("Worker 心跳与登记不符")
        os.kill(pid, 0)
        return pid

    def wait_worker(self):
        for _ in range(100):
            try:
                return self.worker()
            except (AssertionError, sqlite3.Error, ProcessLookupError):
                time.sleep(0.25)
        raise AssertionError("等待 Worker 超时")

    def stopped(self):
        if (
            self.pid.exists()
            or self.stamp.exists()
            or list((self.state / "run/workers").glob("*.pid"))
        ):
            raise AssertionError("进程登记未清空")
        if self.control("status")["state"] != "stopped":
            raise AssertionError("平台尚未停止")


def soak(lab, report, until, interval):
    """One bounded, loopback-only run, including three scheduled clean restarts."""
    start = time.time()
    next_restart = 1
    report.mkdir(parents=True, exist_ok=True)
    record = report / "samples.jsonl"
    if record.exists():
        raise RuntimeError("已有测试记录，请指定新的报告目录")
    events = []
    restarts = 0
    previous = 0.0
    max_gap = 0.0
    failures = 0
    stopped = False
    pid = 0

    def emit(kind, **info):
        row = dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), kind=kind, **info)
        events.append(row)
        with record.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def clock(ts):
        return time.strftime("%H:%M:%S", time.localtime(ts))

    def publish(final=False):
        valid = [item for item in events if item["kind"] == "sample"]
        delays = [item["ms"] for item in valid]
        state = (
            "运行中"
            if not final
            else (
                "通过"
                if not failures
                and stopped
                and restarts == 3
                and max_gap <= interval + 60
                else "需检查"
            )
        )
        summary = dict(
            status=state,
            start=clock(start),
            last=clock(time.time()),
            plannedEnd=clock(until),
            elapsedSeconds=round(time.time() - start),
            intervalSeconds=interval,
            successfulSamples=len(valid),
            failures=failures,
            verifiedRestarts=restarts,
            maxSampleGapSeconds=round(max_gap, 1),
            maxCheckMs=max(delays, default=0),
            stopVerified=stopped,
            lab=str(lab.root),
            port=lab.port,
            runner=os.getpid(),
        )
        path = report / "summary.json"
        tmp = report / "summary.new"
        tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
        tmp.replace(path)
        lines = [
            "# AI 视频生产平台 · 启动器持续运行验收",
            "",
            "当前状态为 **" + state + "**。本轮只检查独立副本，未对现役项目执行启停。",
            "",
            f"- 开始 {clock(start)}，最近采样 {clock(time.time())}，计划结束 {clock(until)}。",
            f"- 通过 {len(valid)} 次，异常 {failures} 次，最大采样间隔 {max_gap:.1f} 秒。",
            f"- 计划三次重启，已验证 {restarts} 次。每次检查旧进程退出及新服务就绪。",
            f"- 收尾核实 API、Worker 登记和临时端口已释放　{'是' if stopped else '尚未确认'}。",
            "",
            "## 关键记录",
            "",
        ]
        for row in events:
            if row["kind"] != "sample":
                lines.append(f"- {row['at']}　{row['description']}")
        tmp = report / "progress.new"
        tmp.write_text("\n".join(lines) + "\n")
        tmp.replace(report / "启动器持续运行验收.md")

    try:
        emit("begin", description="开始独立数据库和本机回环端口测试")
        result = lab.control("start")
        pid = result["pid"]
        worker = lab.wait_worker()
        emit("start", description=f"API {pid} 就绪，Worker {worker} 已写心跳")
        while time.time() < until:
            now = time.time()
            if previous:
                max_gap = max(max_gap, now - previous)
            previous = now
            try:
                if (
                    next_restart <= 3
                    and now >= start + (until - start) * next_restart / 4
                ):
                    next_restart += 1
                    old = pid
                    old_worker = worker
                    new = lab.control("restart")
                    pid = new["pid"]
                    worker = lab.wait_worker()
                    if pid == old or worker == old_worker:
                        raise AssertionError("重启后进程号没有变化")
                    for target in [old, old_worker]:
                        try:
                            os.kill(target, 0)
                        except ProcessLookupError:
                            continue
                        raise AssertionError("重启后旧进程仍然存在")
                    restarts += 1
                    emit(
                        "restart",
                        description=f"重启完成，API {old} → {pid}，Worker {old_worker} → {worker}",
                    )
                before = time.monotonic()
                status = lab.control("start" if len(events) % 10 == 0 else "status")
                if (
                    status["state"] != "running"
                    or status["pid"] != pid
                    or status["url"] != lab.url
                    or status["lan"]
                ):
                    raise AssertionError("回环地址、API 或登记不一致")
                if worker != lab.worker():
                    raise AssertionError("Worker 意外变更")
                if len(events) % 5 == 0:
                    for key in ["api", "worker", "launcher"]:
                        if lab.control("logs", key)["state"] != "logs":
                            raise AssertionError("日志读取失败")
                emit(
                    "sample",
                    pid=pid,
                    worker=worker,
                    ms=round(1000 * (time.monotonic() - before)),
                )
            except Exception as exc:
                failures += 1
                emit("failure", description="采样异常 " + str(exc)[:280])
            publish()
            time.sleep(max(0, min(until, now + interval) - time.time()))
    except Exception as exc:
        failures += 1
        emit("failure", description="启动或调度异常 " + str(exc)[:280])
    finally:
        try:
            lab.control("stop")
            lab.stopped()
            stopped = True
            emit(
                "stop", description="确认测试服务、受管 Worker 已停止，登记与端口已释放"
            )
        except Exception as exc:
            failures += 1
            emit("failure", description="测试服务清理异常 " + str(exc)[:280])
        if previous:
            max_gap = max(max_gap, time.time() - previous)
        publish(True)
    if failures or restarts != 3 or not stopped or max_gap > interval + 60:
        raise SystemExit(1)


def main():
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument(
        "--until", type=float, required=True, help="Unix timestamp, at most 5h ahead"
    )
    p.add_argument("--interval", type=int, default=60)
    opts = p.parse_args()
    if not 60 <= opts.until - time.time() <= 18000 or not 5 <= opts.interval <= 300:
        p.error("结束时间或采样间隔超出范围")
    with tempfile.TemporaryDirectory(prefix="fv-platform-check-") as tmp:
        lab = TestPlatform(Path(tmp))
        soak(lab, opts.report.resolve(), opts.until, opts.interval)


if __name__ == "__main__":
    main()
