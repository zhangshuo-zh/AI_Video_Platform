import gzip

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("path", ["/", "/js/app.js", "/css/app.css"])
def test_frontend_compression_and_revalidation(path):
    from main import app

    client = TestClient(app)
    plain = client.get(path, headers={"Accept-Encoding": "identity"})
    with client.stream("GET", path, headers={"Accept-Encoding": "gzip"}) as zipped:
        raw_gzip = b"".join(zipped.iter_raw())
    assert plain.status_code == zipped.status_code == 200
    assert "content-encoding" not in plain.headers
    assert zipped.headers["content-encoding"] == "gzip"
    assert len(raw_gzip) < int(plain.headers["content-length"]) * 0.45
    assert plain.content == gzip.decompress(raw_gzip)
    assert "accept-encoding" in zipped.headers["vary"].lower()
    assert zipped.headers["cache-control"] == "no-cache"
    warm = client.get(path, headers={"If-None-Match": zipped.headers["etag"]})
    assert warm.status_code == 304
    assert warm.headers["cache-control"] == "no-cache"
    assert not warm.content


def test_frontend_range_stays_uncompressed():
    from main import app

    response = TestClient(app).get(
        "/css/app.css", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-2047"},
    )
    assert response.status_code == 206
    assert len(response.content) == 2048
    assert "content-encoding" not in response.headers
