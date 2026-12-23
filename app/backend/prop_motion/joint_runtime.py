"""Resolve the optional landmark runtime without importing native libraries in the API."""

import os
from pathlib import Path


def runtime_dir():
    home = Path(os.environ.get("FASTVIDEO_AI_HOME", Path.home() / "AI工作台"))
    return Path(os.environ.get("FASTVIDEO_PROP_LANDMARKS", home / "01程序" / "PropLandmarks"))


def installed():
    root = runtime_dir()
    return all(
        (root / name).is_file()
        for name in ("pose.task", "landmarker.task", "python/mediapipe/__init__.py")
    )
