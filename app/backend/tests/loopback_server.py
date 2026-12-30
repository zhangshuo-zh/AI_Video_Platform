"""Local HTTP fixtures keep real requests and bound the delay of shutdown()."""

from contextlib import contextmanager
from threading import Thread


@contextmanager
def serving(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive(), "loopback server thread did not exit"
