"""Local platform controller. Never inspect or signal real processes in these tests."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import platform_service as service


@pytest.fixture
def registered(tmp_path, monkeypatch):
    monkeypatch.setenv("FASTVIDEO_WORKER_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("FASTVIDEO_PORT", "8000")
    monkeypatch.setenv("FASTVIDEO_HOST", "127.0.0.1")
    run = tmp_path / "run"
    run.mkdir()
    (run / "api.pid").write_text("6385\n")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service, "process_cwd", lambda pid: service.ROOT)
    monkeypatch.setattr(
        service,
        "process_identity",
        lambda pid: ("birth", ".venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port 8200"),
    )
    monkeypatch.setattr(service.os, "kill", Mock(side_effect=AssertionError("unexpected signal")))
    monkeypatch.setattr(service, "launch", Mock(side_effect=AssertionError("unexpected launch")))
    return run


def test_legacy_foreground_is_reused_without_rebinding(registered, monkeypatch):
    monkeypatch.setattr(service, "healthy", lambda _: True)
    monkeypatch.setattr(service, "lan_addresses", lambda _: [])
    assert service.operate("start", [])["url"] == "http://127.0.0.1:8200/"
    assert service.operate("status", [])["pid"] == 6385
    with pytest.raises(service.Problem, match="已经在跑"):
        service.operate("foreground", [])


@pytest.mark.parametrize("bad", ["0", "1", "-1", "2 3", "2147483648", ""])
def test_invalid_pid_stops_nothing(registered, bad):
    (registered / "api.pid").write_text(bad)
    with pytest.raises(service.Problem, match="登记异常"):
        service.operate("restart", [])


@pytest.mark.parametrize("case", ["cwd", "time", "shell", "unknown", "symlink", "changed"])
def test_refuse_ambiguous_process(registered, monkeypatch, case):
    if case == "cwd":
        monkeypatch.setattr(service, "process_cwd", lambda _pid: registered)
    if case == "time":
        (registered / "api.birth").write_text("6385 other")
    if case == "shell":
        monkeypatch.setattr(
            service,
            "process_identity",
            lambda _pid: (
                "birth",
                "/bin/bash fake /bin/python -m uvicorn main:app --host 0.0.0.0 --port 8200",
            ),
        )
    if case == "unknown":
        monkeypatch.setattr(service, "process_identity", lambda _pid: None)
    if case == "symlink":
        (registered / "api.birth").symlink_to(registered / "missing")
    if case == "changed":
        monkeypatch.setattr(service, "process_cwd", Mock(side_effect=[service.ROOT, None]))
    with pytest.raises(service.Problem):
        service.operate("restart", [])
    assert (registered / "api.pid").read_text().strip() == "6385"


def test_unhealthy_means_no_address(registered, monkeypatch):
    monkeypatch.setattr(service, "healthy", lambda _: False)
    status = service.operate("status", [])
    assert status["state"] == "starting" and not status["url"] and not status["lan"]


def test_stop_failure_blocks_restart(registered, monkeypatch):
    monkeypatch.setattr(service, "alive", lambda _: False)
    monkeypatch.setattr(
        service.subprocess, "run", lambda *args, **kw: SimpleNamespace(returncode=1, stdout="busy")
    )
    with pytest.raises(service.Problem, match="Worker"):
        service.operate("restart", [])


def test_locked_and_invalid_target(registered, monkeypatch):
    with service.locked(registered), pytest.raises(service.Problem, match="正在进行"):
        service.operate("stop", [])
    for port in ["0", "-1", "abc", "65536"]:
        monkeypatch.setenv("FASTVIDEO_PORT", port)
        with pytest.raises(service.Problem, match="端口"):
            service.operate("restart", [])


@pytest.mark.parametrize(
    ("code", "body", "ok"),
    [
        (200, b'{"ok":true,"project_count":0}', True),
        (302, b'{"ok":true,"project_count":0}', False),
        (200, b'{"ok":true,"project_count":false}', False),
        (200, b'{"ok":true}', False),
        (200, b"not json", False),
    ],
)
def test_health_contract(registered, monkeypatch, code, body, ok):
    factory = Mock()
    monkeypatch.setattr(service.http.client, "HTTPConnection", factory)
    conn = factory.return_value
    conn.getresponse.return_value = SimpleNamespace(status=code, read=lambda n: body)
    assert service.healthy(service.registration(registered)) is ok
    assert factory.call_args.args == ("127.0.0.1", 8200)
    assert conn.request.call_args.args == ("GET", "/api/health")
    conn.close.assert_called_once()


def test_only_lan_links(monkeypatch):
    output = """utun3: flags=<UP>
    inet 10.0.0.1
en0: flags=<UP,RUNNING>
    inet 192.168.1.9
    inet 192.168.1.9
    inet 169.254.1.1
    inet 8.8.8.8
en2: flags=<BROADCAST>
    inet 10.1.2.3
"""
    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=output))
    assert service.lan_addresses(service.Instance(88, "test", "0.0.0.0", 8011)) == [
        "http://192.168.1.9:8011/"
    ]
    assert service.lan_addresses(service.Instance(88, "test", "127.0.0.1", 8011)) == []


def test_log_preview_bounded_and_masked(tmp_path):
    (tmp_path / "api.log").write_text(
        "x" * 35000 + "\n" + "old\n" * 120 + "初始口令是 1234\nGET /api?a=abc\npassword=xx\nhello"
    )
    preview = service.read_log(tmp_path, "api")
    assert preview.endswith("hello") and len(preview.splitlines()) == 100
    assert all(s not in preview for s in ["1234", "abc", "xx"])
    (tmp_path / "worker.log").symlink_to(tmp_path / "api.log")
    with pytest.raises(service.Problem):
        service.read_log(tmp_path, "worker")
    with pytest.raises(service.Problem):
        service.read_log(tmp_path, "../../api")
    assert not service.read_log(tmp_path, "launcher")
