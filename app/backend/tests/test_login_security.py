"""认证边界通过实际 HTTP 路由验证。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from repositories.users import LoginThrottle, users
from routers import auth
from security import hash_password


@pytest.fixture(autouse=True)
def throttle(monkeypatch):
    guard = LoginThrottle(5, 300)
    monkeypatch.setattr(auth, "login_throttle", guard)
    return guard


def test_large_requests_rejected_before_verification(client, monkeypatch):
    monkeypatch.setattr(auth, "verify_password", lambda *_: pytest.fail("不应执行 scrypt"))
    for name, password in [("n" * 129, "test"), ("test", "p" * 1025)]:
        r = client.post("/api/auth/login", json={"username": name, "password": password})
        assert r.status_code == 422 and "p" * 100 not in r.text
    response = client.post("/api/auth/login", content=iter([b'{"foo":"', b"x" * 17000, b'"}']),
                           headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_long_legacy_password_can_be_changed(client):
    username, old = "legacy_" + uuid4().hex[:10], "密" * 1024
    users.create(username, "旧账号", hash_password(old), role_codes=["editor"])
    result = client.post("/api/auth/login", json={"username": username, "password": old})
    assert result.status_code == 200
    assert "httponly" in result.headers["set-cookie"].lower()
    assert "samesite=strict" in result.headers["set-cookie"].lower()
    for size, status in ((65, 422), (64, 200)):
        response = client.post("/api/auth/password", json={"old_password": old, "new_password": "密" * size})
        assert response.status_code == status


def test_cross_account_limit_expires_and_isolated_by_client(app, monkeypatch, throttle):
    monkeypatch.setattr(auth, "verify_password", lambda *_: False)
    c = TestClient(app, client=("192.0.2.9", 1000))
    for i in range(20):
        assert c.post("/api/auth/login", json={"username": f"fake{i}", "password": "bad"}).status_code == 401
    throttle.reset("fake0", "192.0.2.9")
    body = {"username": "another", "password": "bad"}
    r = c.post("/api/auth/login", json=body)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert TestClient(app, client=("192.0.2.10", 1000)).post("/api/auth/login", json=body).status_code == 401
    import time
    from types import SimpleNamespace
    import repositories.users as repo
    now = time.monotonic()
    monkeypatch.setattr(repo, "time", SimpleNamespace(monotonic=lambda: now + 301))
    assert c.post("/api/auth/login", json=body).status_code == 401
    assert len(throttle._fails) == 2


def test_login_saturation_is_bounded_and_recovers(app, monkeypatch):
    ready, release = Barrier(5, timeout=8), Event()

    def busy(*args):
        ready.wait()
        release.wait(8)
        return False

    monkeypatch.setattr(auth, "verify_password", busy)
    body = {"username": "missing", "password": "wrong"}

    def attempt():
        return TestClient(app).post("/api/auth/login", json=body)

    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = [pool.submit(attempt) for _ in range(4)]
        try:
            ready.wait()
            r = attempt()
            assert r.status_code == 429 and r.headers["retry-after"] == "1"
        finally:
            release.set()
        assert [f.result().status_code for f in pending] == [401] * 4
    monkeypatch.setattr(auth, "verify_password", lambda *_: False)
    assert attempt().status_code == 401
