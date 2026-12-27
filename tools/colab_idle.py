"""Colab-side supervisor for this project's dedicated video experiment runtime."""
import fcntl
import hashlib
import json
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

IDLE_SECONDS = 3600


@contextmanager
def locked(root):
    # Lock only transitions, including the final check and release request.
    with (root / "session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read(root):
    file = root / "session.json"
    return json.loads(file.read_text()) if file.exists() else {}


def write(root, job, phase):
    now = time.monotonic()
    record = {"job": job, "phase": phase, "since": now, "updated": time.time()}
    tmp = root / "session.tmp"
    tmp.write_text(json.dumps(record))
    tmp.replace(root / "session.json")


def reserve(root, job, previous):
    with locked(root):
        old = read(root)
        if old.get("job") == job and old.get("phase") == "uploading":
            return
        if old.get("job") != previous or old.get("phase") not in (None, "idle"):
            raise RuntimeError("Session changed or busy")
        if old and time.monotonic() - old["since"] >= IDLE_SECONDS:
            raise RuntimeError("Session is expiring")
        (root / job).mkdir()
        write(root, job, "uploading")


def submit(root, job, digest, count):
    with locked(root):
        if read(root).get("job") != job:
            raise RuntimeError("Stale upload")
        if read(root)["phase"] != "uploading":
            return
        path = root / job
        data = b"".join((path / f"part{i}").read_bytes() for i in range(count))
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Batch archive checksum failed")
        archive = path / "kit.zip"
        archive.write_bytes(data)
        write(root, job, "queued")


def render(root, job):
    path = root / job
    with zipfile.ZipFile(path / "kit.zip") as kit:
        kit.extractall(path)
    # Keep verified weights on the VM. Inputs, receipts and outputs are per job.
    cache = root / "models"
    cache.mkdir(exist_ok=True)
    (path / "models").symlink_to(cache, target_is_directory=True)
    with (path / "gpu.log").open("wb") as log:
        subprocess.run([sys.executable, "-u", "render.py"], cwd=path, stdout=log,
                       stderr=subprocess.STDOUT, check=True)


def release():
    from google.colab import runtime
    runtime.unassign()


def step(root, job, *, run=render, end=release, force=False):
    """Return seconds to sleep, or None when superseded or released."""
    with locked(root):
        current = read(root)
        if current.get("job") != job:
            if force:
                raise RuntimeError("Newer batch owns this runtime")
            return None
        phase = current["phase"]
        if phase == "released":
            return None
        if force and phase != "idle":
            raise RuntimeError("Batch has not finished")
        if phase in ("idle", "uploading"):
            left = current["since"] + IDLE_SECONDS - time.monotonic()
            if not force and left > 0:
                return min(left, 5 if phase == "uploading" else 60)
            end()
            write(root, job, "released")
            return None
        if phase != "queued":
            raise RuntimeError("Unexpected worker state")
        write(root, job, "running")
    try:
        run(root, job)
    except Exception as exc:
        # Keep the release timer even if setup or the renderer failed.
        (root / job / "failed.txt").write_text(type(exc).__name__)
    finally:
        with locked(root):
            write(root, job, "idle")
    return 0


def watch(root, job):
    while root.is_dir():
        try:
            delay = step(root, job)
        except Exception as exc:
            print("Watchdog error", type(exc).__name__, flush=True)
            delay = 30
        if delay is None:
            return
        time.sleep(delay)


def start(root, job, previous, script):
    root.mkdir(exist_ok=True)
    reserve(root, job, previous)
    # A repeated notebook request must not start two workers.
    with locked(root):
        marker = root / job / "watch.pid"
        if marker.exists():
            return
        with (marker.parent / "watch.log").open("ab") as log:
            p = subprocess.Popen([sys.executable, str(script), job], cwd=root,
                                 stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        marker.write_text(str(p.pid))


if __name__ == "__main__":
    watch(Path.cwd(), sys.argv[1])
