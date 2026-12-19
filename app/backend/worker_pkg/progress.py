"""Extract bounded counters from sanitized, complete subprocess lines. No free text leaves here."""
from __future__ import annotations

import re
import sqlite3
import time

from repositories.jobs import jobs

# Deliberately ignore bare percentages (download cache, memory, prompt text) and ffmpeg fps.
_FRAME = re.compile(r"^\s*frame=\s*([0-9]{1,10})(?:\s+fps=|\s*$)")
_PERCENT = re.compile(
    r"^\s*(downloading|download|sampling|inference|steps):\s*([0-9]{1,3})%(?:\||\s*$)", re.I)
_PHASES = {"downloading": "download", "download": "download",
           "sampling": "inference", "inference": "inference", "steps": "inference"}


def counter(line: str) -> tuple[str, int] | None:
    frame = _FRAME.match(line)
    if frame:
        return "encode", int(frame[1])
    bar = _PERCENT.match(line)
    if bar and int(bar[2]) <= 100:
        return _PHASES[bar[1].lower()], int(bar[2])
    return None


class ProgressObserver:
    """Sample a counter at most every two seconds, with immediate phase transitions."""

    def __init__(self, job_id: int, worker_id: str):
        self.job_id = job_id
        self.worker_id = worker_id
        self.phase = ""
        self.peaks: dict[str, int] = {}
        self.next_at = 0.0

    def __call__(self, line: str) -> None:
        sample = counter(line)
        if not sample:
            return
        phase, value = sample
        if value <= self.peaks.get(phase, -1):
            return
        now = time.monotonic()
        if self.phase == phase and now < self.next_at:
            return
        self.next_at = now + 2.0
        self.phase = phase
        try:
            if jobs.record_progress(self.job_id, self.worker_id, phase, value):
                self.peaks[phase] = value
        except sqlite3.Error:
            # Telemetry must not turn a successful or already billed job into a retry.
            return
