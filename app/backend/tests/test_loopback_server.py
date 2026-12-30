from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from loopback_server import serving


def test_loopback_cleanup_after_exception():
    server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    with pytest.raises(RuntimeError, match="fixture failure"):
        with serving(server):
            assert server.fileno() >= 0
            raise RuntimeError("fixture failure")
    assert server.fileno() == -1
