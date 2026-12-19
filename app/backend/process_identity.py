"""Local process birth time and command, shared by the API and worker controllers."""

from __future__ import annotations

import hashlib
import os
import subprocess


def process_identity(pid: int) -> tuple[str, str] | None:
    """同一次 ps 读取启动时间与命令，命令只在内存核验，不进日志或登记文件。"""
    env = os.environ.copy()
    env.pop("LC_ALL", None)
    env["LC_TIME"] = "C"
    env["LC_CTYPE"] = "UTF-8" if os.uname().sysname == "Darwin" else "C.UTF-8"
    try:
        probe = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "lstart=", "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2,
            env=env,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    fields = probe.stdout.strip().split(None, 5)
    if probe.returncode or len(fields) != 6:
        return None
    return hashlib.sha256(" ".join(fields[:5]).encode()).hexdigest(), fields[5]
