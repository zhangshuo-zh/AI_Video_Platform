"""Keep a database lease alive while the caller is blocked on external work."""
import sqlite3
import threading
from contextlib import contextmanager

from log import get_logger


@contextmanager
def heartbeat(interval, renew):
    stopped = threading.Event()

    def beat():
        while not stopped.wait(interval):
            try:
                if not renew():
                    return
            except sqlite3.OperationalError as exc:
                get_logger(__name__).warning("lease_heartbeat_failed error=%s", type(exc).__name__)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()
