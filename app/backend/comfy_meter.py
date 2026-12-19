"""ComfyUI 运行窗口的设备采样和引擎计时。采样失败不影响视频回收。"""
from __future__ import annotations

import json
from http.client import HTTPException
from threading import Event, Thread
from urllib.request import Request

import safenet
from response_io import read_bounded


def execution_ms(status: dict) -> int | None:
    """只在同一轮引擎事件之间相减，不混用两台机器的时钟。"""
    start = None
    messages = status.get("messages")
    for pair in messages if isinstance(messages, list) else []:
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[1], dict):
            continue
        event, detail = pair
        ts = detail.get("timestamp")
        if type(ts) is not int:
            continue
        if event == "execution_start":
            start = ts
        elif event in ("execution_success", "execution_error", "execution_interrupted") and start is not None:
            if 0 < ts - start <= 7 * 86400000:
                return ts - start
    return None


def _get(url: str, headers: dict) -> dict:
    safenet.check_url(url)
    with safenet.safe_urlopen(Request(url, headers=headers), timeout=2) as response:
        data = json.loads(read_bounded(response, 4 * 1024**2))
    return data if isinstance(data, dict) else {}


class Meter:
    """采样的是运行期间设备整体已用显存，不把设备容量或进程 RSS 当作峰值。"""

    def __init__(self):
        self.stop = Event()
        self.gpu: dict = {}
        self.duration: int | None = None
        self.transfer: int | None = None
        self.thread: Thread | None = None

    def start(self, endpoint, headers, prompt_id):
        self.thread = Thread(target=self._watch, args=(endpoint, headers, prompt_id), daemon=True)
        self.thread.start()

    def _watch(self, endpoint, headers, prompt_id):
        while not self.stop.is_set():
            try:
                self.sample(endpoint, headers, prompt_id)
            except (OSError, HTTPException, ValueError, RecursionError):
                pass
            self.stop.wait(2)

    def sample(self, endpoint, headers, prompt_id):
        rows = _get(endpoint + "/queue", headers).get("queue_running")
        if not isinstance(rows, list) or not any(isinstance(r, list) and len(r) > 1 and r[1] == prompt_id for r in rows):
            return
        devices = _get(endpoint + "/system_stats", headers).get("devices")
        if self.stop.is_set() or not isinstance(devices, list):
            return
        for device in devices:
            if not isinstance(device, dict) or device.get("type") not in ("cuda", "xpu", "rocm"):
                continue
            total, free = device.get("vram_total"), device.get("vram_free")
            if type(total) is not int or type(free) is not int or not 0 <= free <= total < 2**60 or not total:
                continue
            self.gpu = dict(device=str(device.get("name") or device["type"])[:100],
                            total_bytes=total, peak_bytes=max(self.gpu.get("peak_bytes", 0), total-free),
                            samples=self.gpu.get("samples", 0)+1)
            return

    def snapshot(self) -> dict:
        return {"execution_ms": self.duration, "transfer_ms": self.transfer, "gpu": self.gpu or None}
