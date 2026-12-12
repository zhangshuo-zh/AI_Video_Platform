"""同次开机的 Worker 共享单调时钟，跨启动或旧版记录沿用本地时间。"""
from pathlib import Path
import subprocess
import sys
from time import monotonic


def _boot_id() -> str | None:
    try:
        if sys.platform == "darwin":
            value = subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                stderr=subprocess.DEVNULL, text=True, timeout=2)
        elif sys.platform.startswith("linux"):
            value = Path("/proc/sys/kernel/random/boot_id").read_text()
        else:
            return None
        return value.strip() or None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


BOOT_ID = _boot_id()


def expired(until, snapshot, boot_id, deadline, wall_now) -> bool:
    if not until:
        return True
    if BOOT_ID and boot_id == BOOT_ID and deadline is not None and snapshot == until:
        return monotonic() >= deadline
    return until < wall_now
