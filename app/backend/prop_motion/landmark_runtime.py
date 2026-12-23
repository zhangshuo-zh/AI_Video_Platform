"""Bounded numerical workers for hand checks and prop tracking."""

import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
import runtime

ROOT = Path(__file__).resolve().parents[1]
SLOT = BoundedSemaphore(1)


def _python():
    home = runtime.fastmetal_home()
    if not home:
        home = (
            Path(os.environ.get("FASTVIDEO_AI_HOME", Path.home() / "AI工作台")) / "01程序/FastVideo"
        )
    binary = runtime.fastmetal_python(home)
    if not binary:
        raise ValueError("请先在运行环境配置 FastVideo 目录，跟踪需要 OpenCV、NumPy 和 PyAV")
    return binary.absolute()


def run(folder, steps):
    python = _python()
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "HOME",
            "LANG",
            "TMPDIR",
            "SYSTEMROOT",
            "FASTVIDEO_AI_HOME",
            "FASTVIDEO_PROP_LANDMARKS",
        )
        if k in os.environ
    }
    env.update(
        PYTHONNOUSERSITE="1",
        MPLCONFIGDIR=str(folder / "mpl"),
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    for module, flags in steps:
        try:
            proc = subprocess.run(
                [str(python), "-m", "prop_motion." + module, *flags, str(folder)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=150 if module == "anatomy_preview" else 60,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("跟踪超时，请缩短视频") from exc
        if proc.returncode:
            if b"ModuleNotFoundError" in proc.stderr:
                raise ValueError("FastVideo 环境需包含 OpenCV、NumPy 和 PyAV")
            reason = proc.stdout.decode("utf-8", "replace").strip()
            if proc.returncode == 2 and reason and len(reason) <= 90 and "/" not in reason:
                raise ValueError(reason)
            raise ValueError("视频解析或跟踪失败，请检查编码与关键帧")
