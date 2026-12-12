"""Keep a database lease alive while the caller is blocked on external work."""
import sqlite3
import threading
from contextlib import contextmanager

from log import get_logger


@contextmanager
def heartbeat(interval, renew):
    stopped = threading.Event()

    def beat():
        delay = interval
        misses = 0
        while not stopped.wait(delay):
            try:
                if not renew():
                    return
                delay, misses = interval, 0
            except sqlite3.Error as exc:
                misses += 1
                delay = min(interval, 0.25 * 2 ** min(misses - 1, 4))
                if misses == 1 or misses % 25 == 0:
                    get_logger(__name__).warning("lease_heartbeat_failed error=%s misses=%d",
                                                 type(exc).__name__, misses)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()
