"""从网页启停 worker（0048）。

这个模块能出错的地方几乎都不是"代码写错了"，而是**判活判错**：进程明明退了，
却认为它还在；或者反过来。所以测试的重点是那几条判据，不是"接口返回 200"。

一条真实踩到的 bug 被钉在这里（`test_本进程起的_worker_退出后要及时判死`）：
worker 被 SIGTERM 后 0.5 秒就优雅退了，但因为父进程还没 `wait()`，
它是个**僵尸**——`kill(pid, 0)` 对僵尸照样返回成功，于是判活一直为真，
8 秒后走进强杀分支，回执写成"8 秒内没退，已强杀"。**一次干净的优雅退出
被报成了强杀**，而且会误导人去查"为什么 worker 不肯退"。
"""
from __future__ import annotations

import os
import signal
import sys
import time

import pytest


@pytest.fixture()
def sup(tmp_path, monkeypatch):
    """每个测试一个独立的 PID 文件与日志，互不干扰，也不碰现役 data/。"""
    monkeypatch.setenv("FASTVIDEO_DB", str(tmp_path / "t.db"))
    from migrate import migrate
    migrate(verbose=False)

    import worker_supervisor as module
    monkeypatch.setattr(module, "RUN_DIR", tmp_path / "run")
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(module, "PID_DIR", tmp_path / "run" / "workers")
    monkeypatch.setattr(module, "WORKER_PID", tmp_path / "run" / "worker.pid")
    monkeypatch.setattr(module, "WORKER_LOG", tmp_path / "logs" / "worker.log")
    module._LAUNCHED.clear()
    yield module
    # 收拾：本测试起的进程一律杀掉，别留给下一个测试
    for pid in list(module._LAUNCHED):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    module._LAUNCHED.clear()


def _spawn_sleeper(sup, seconds: float = 30.0):
    """起一个"占着不放"的假 worker：不是真 worker.py，只为测判活与停止。

    用当前解释器跑 `sleep`，与真 worker 的进程形态一致（同一 Popen 语义）。
    """
    import subprocess
    proc = subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({seconds})"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    sup._LAUNCHED[proc.pid] = proc
    sup.PID_DIR.mkdir(parents=True, exist_ok=True)
    (sup.PID_DIR / f"{proc.pid}.pid").write_text(str(proc.pid))
    return proc


def _proc_stat(pid: int) -> str | None:
    """`ps -o stat=` 的第一列（`Z` 开头＝僵尸）。查不到返回 None。"""
    import subprocess
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    text = out.stdout.strip()
    return text or None


def _kill0(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class TestLiveness:
    """判活：这是整个模块最容易错的地方。"""

    def test_僵尸进程不能被判成活着(self, sup):
        """**这是本模块最关键的一条**，钉的是一个真踩到的 bug。

        本进程起的 worker 退出后、父进程 poll() 之前是个**僵尸**：
        进程表里还占着那个号，`kill(pid, 0)` 照样返回成功（实测
        `ps -o stat` 显示 `Z` 而 kill -0 为 True）。于是：
        SIGTERM → worker 0.5 秒优雅退出 → 判活一直为真 → 8 秒后走强杀分支
        → 回执写成「8 秒内没退，已强杀」。**一次干净的退出被报成强杀**，
        还会误导人去查"worker 为什么不肯退"，而那件事根本没发生。

        **测试必须先造出僵尸状态再断言**：不能先调 `_reap()`/`poll()`
        ——那一步会把僵尸回收掉，之后 `kill -0` 自然返回 False，
        这条测试就变成永远绿的假绿（第一版就是这么写的，变异验红时没抓住）。
        """
        proc = _spawn_sleeper(sup, 30)
        assert sup._pid_alive(proc.pid) is True

        os.kill(proc.pid, signal.SIGTERM)
        # 等它真的死透——但**全程不碰 poll()**，让它保持僵尸
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            stat = _proc_stat(proc.pid)
            if stat is None or stat.startswith("Z"):
                break
            time.sleep(0.05)

        stat = _proc_stat(proc.pid)
        if stat is None:
            pytest.skip("这台机器上进程已完全消失，造不出僵尸状态")
        assert stat.startswith("Z"), f"没造出僵尸，实际 stat={stat}"

        # 僵尸：kill -0 仍为 True，但 poll() 说它退了
        assert _kill0(proc.pid) is True, "沙箱行为变了：僵尸的 kill -0 居然为 False"
        assert sup._pid_alive(proc.pid) is False, (
            "僵尸被判成活着——判活退回了 kill -0，强杀误报的 bug 回来了")

    def test_stop_不把优雅退出报成强杀(self, sup):
        """端到端复现那个回执错误：0.5 秒退出的进程，回执里不许出现"已强杀"。"""
        _spawn_sleeper(sup, 30)
        started = time.monotonic()
        result = sup.stop()
        elapsed = time.monotonic() - started
        assert result["ok"] is True
        assert not any("已强杀" in m for m in result["messages"]), (
            f"优雅退出被报成强杀：{result['messages']}")
        assert elapsed < 5, f"停一个立刻响应的进程花了 {elapsed:.1f} 秒，说明判活没及时"

    def test_别人起的进程用_kill_判活(self, sup):
        """不是本进程起的（没有 Popen 句柄）走 kill -0。
        这条防的是"只认 _LAUNCHED，把 run.sh 起的 worker 判成死的"。"""
        proc = _spawn_sleeper(sup, 30)
        # 假装不是我们起的：把句柄摘掉
        sup._LAUNCHED.pop(proc.pid)
        try:
            assert sup._pid_alive(proc.pid) is True, (
                "没有 Popen 句柄时应退回 kill -0，而不是一律判死")
        finally:
            os.kill(proc.pid, signal.SIGKILL)

    def test_不存在的进程判死(self, sup):
        assert sup._pid_alive(0) is False
        assert sup._pid_alive(-1) is False
        assert sup._pid_alive(999999) is False


class TestPidFile:
    """PID 文件是与 `run.sh` 共用的唯一握手点。"""

    def test_没有文件时报未运行(self, sup):
        state = sup.current()
        assert state["running"] is False
        assert state["count"] == 0
        assert state["pids"] == []
        assert state["stale_pids"] == []

    def test_残留_PID_要如实报出来(self, sup):
        """上次强杀/断电留下的号不该被说成"从未启动"——那会掩盖异常。"""
        sup.PID_DIR.mkdir(parents=True, exist_ok=True)
        (sup.PID_DIR / "999999.pid").write_text("999999")
        state = sup.current()
        assert state["running"] is False
        assert 999999 in state["stale_pids"]

    def test_写坏的_PID_文件当没有(self, sup):
        """文件里是垃圾就返回 None，不要把 int() 异常抛到界面上。"""
        sup.PID_DIR.mkdir(parents=True, exist_ok=True)
        (sup.PID_DIR / "abc.pid").write_text("not-a-number")
        assert sup.read_pid() is None
        assert sup.current()["running"] is False


class TestStartStop:
    """启停语义。"""

    def test_超过上限才被拒(self, sup):
        """0049 起多开是合法需求（`claim_next` 靠 BEGIN IMMEDIATE 保证不重复领取），
        所以"已经有在跑"不再是错误；仍然要挡的是**开太多**——
        8 个以上的解释器加模型进程在 16 GB 机器上必然 OOM。"""
        result = sup.start(count=sup.MAX_WORKERS + 1)
        assert result["ok"] is False
        assert "上限" in result["message"]

    def test_停止是幂等的(self, sup):
        """停一个本来就没跑的不算错误：刷新后重复点不该报红。"""
        result = sup.stop()
        assert result["ok"] is True
        assert any("没有 worker 在跑" in m for m in result["messages"])

    def test_停止会清掉残留_PID(self, sup):
        sup.PID_DIR.mkdir(parents=True, exist_ok=True)
        (sup.PID_DIR / "999999.pid").write_text("999999")
        result = sup.stop()
        assert result["ok"] is True
        assert any("残留" in m for m in result["messages"])
        assert not (sup.PID_DIR / "999999.pid").exists(), "残留的 PID 文件该被清掉"

    def test_停止先_SIGTERM_不直接强杀(self, sup):
        """真 worker 装了信号处理，SIGTERM 会让它跑完当前这一轮再退。
        直接 SIGKILL 会留 running 状态给 recover_stale 收——能不用就不用。"""
        proc = _spawn_sleeper(sup, 30)
        result = sup.stop()
        assert result["ok"] is True
        assert not any("已强杀" in m for m in result["messages"]), (
            f"sleep 收到 SIGTERM 立刻退，不该走到强杀：{result['messages']}")
        assert proc.poll() is not None

    def test_起不来的_worker_要说原因(self, sup, monkeypatch):
        """进程起来了但没写心跳 → 报失败并带日志尾部，不报成功。
        "界面说成功而队列不动"是最坏的情况。"""
        monkeypatch.setattr(sup, "START_TIMEOUT_SECONDS", 1.0)
        monkeypatch.setattr(sup, "_heartbeat_written_since",
                            lambda pid, *, since: False)
        proc = _spawn_sleeper(sup, 30)
        # 把 PID 文件清掉，让 start() 认为可以起
        (sup.PID_DIR / f"{proc.pid}.pid").unlink()
        # 这次的 start 会真起 worker.py（它连的是临时库，能起来但没心跳判断被我们
        # 强制为 False）——所以必然走超时分支
        result = sup.start()
        try:
            assert result["ok"] is False
            assert "没有写心跳" in result["message"]
        finally:
            os.kill(proc.pid, signal.SIGKILL)


    def test_启动的_worker_自成进程组(self, sup):
            """孤儿防护的可验证形式：worker 的 pgid 必须等于它自己的 pid。

            `start_new_session=True` 让子进程 `setsid()`——它成为新会话与新进程组
            的组长。这样 API 重启/退出时不会连带杀掉 worker（它不在 API 的进程组里），
            也不会被 uvicorn reloader 那种壳进程带成孤儿。

            为什么不直接断言"API 重启后 worker 还活着"：那要真重启 API，
            测试里做不成也不该做。**进程组归属才是那个保证的机制本身**，
            验它比验一个模拟的重启更准。
            """
            # 用真 worker.py 起（要真的走 start() 的那条 Popen 分支）
            sup.WORKER_PID.parent.mkdir(parents=True, exist_ok=True)
            if sup.WORKER_PID.exists():
                # 这里原来写的是 `(sup.PID_DIR / f"{proc.pid}.pid").unlink()`——
                # `proc` 在这个作用域**根本没有定义**（ruff F821 抓到的既有缺陷）。
                # 夹具每次都把 `RUN_DIR` 指到全新的 `tmp_path`，所以
                # `WORKER_PID.exists()` 恒为假、这行从未执行过，`NameError` 一直
                # 藏着。哪天有人复用这个夹具、或把 RUN_DIR 指到真实 `data/run`，
                # 这里就会以 NameError 失败，而失败信息指向一句"文件清理"，
                # 跟真正要测的进程组归属毫无关系。
                # 意图是"清掉可能残留的旧 worker 登记"，删的就是 `WORKER_PID`。
                sup.WORKER_PID.unlink()
            import worker_supervisor as module
            # 心跳判据在临时库里会等满超时；这里只关心进程组，把等待缩到最短
            original = module._heartbeat_written_since
            module._heartbeat_written_since = lambda pid, *, since: True
            module.START_TIMEOUT_SECONDS = 5.0
            try:
                result = sup.start()
            finally:
                module._heartbeat_written_since = original
            assert result["ok"] is True, result
            pid = result["pids"][0]
            try:
                # POSIX 原生接口直接读取进程组，不依赖 ps 列名与跨系统输出格式。
                pgid = os.getpgid(pid)
                assert pgid == pid, (
                    f"worker 的进程组 {pgid} 不等于自己的 pid {pid}——"
                    f"没有 setsid，API 退出会把它带走或让它变孤儿")
            finally:
                os.kill(pid, signal.SIGKILL)
                sup._LAUNCHED.clear()


class TestEnv:
    """环境补齐：不补的话 worker 起得来但跑不了活。"""

    def test_补齐两个运行时变量(self, sup, tmp_path, monkeypatch):
        """`run.sh` 在起 uvicorn 前 export 了这两个（`run.sh:24-35`），
        注释原话「API 与 worker 都要带上，否则系统设置页和实际执行会看到两个答案」。
        API 若是直接 uvicorn 起的就没有，所以这里必须自己补。"""
        fake_home = tmp_path / "home"
        (fake_home / "FastVideo").mkdir(parents=True)
        mflux = fake_home / ".local" / "bin" / "mflux-generate"
        mflux.parent.mkdir(parents=True)
        mflux.write_text("#!/bin/sh\n")
        mflux.chmod(0o755)
        monkeypatch.setenv("HOME", str(fake_home))
        monkeypatch.delenv("FASTVIDEO_FASTMETAL_HOME", raising=False)
        monkeypatch.delenv("FASTVIDEO_MFLUX_BIN", raising=False)

        env = sup._worker_env()
        assert env["FASTVIDEO_FASTMETAL_HOME"] == str(fake_home / "FastVideo")
        assert env["FASTVIDEO_MFLUX_BIN"] == str(mflux)

    def test_已有的值不被覆盖(self, sup, monkeypatch):
        """部署时显式配过的以那个为准——与 `run.sh` 的 `[ -z ... ]` 同义。"""
        monkeypatch.setenv("FASTVIDEO_FASTMETAL_HOME", "/custom/where")
        env = sup._worker_env()
        assert env["FASTVIDEO_FASTMETAL_HOME"] == "/custom/where"


@pytest.mark.parametrize("state", ["missing", "timeout", "zombie", "running"])
def test_外部进程探测缺少ps时保守判活(sup, monkeypatch, state):
    import subprocess
    from types import SimpleNamespace
    monkeypatch.setattr(sup.os, "kill", lambda *_: None)
    def probe(argv, **kwargs):
        assert argv[0] == "ps"
        if state == "missing":
            raise FileNotFoundError("synthetic missing ps")
        if state == "timeout":
            raise subprocess.TimeoutExpired(argv, 3)
        return SimpleNamespace(stdout="Z" if state == "zombie" else "S")
    monkeypatch.setattr(sup.subprocess, "run", probe)
    assert sup._pid_alive(123456789) is (state != "zombie")


def test_权限不足的PID探测不能清理登记(sup, monkeypatch):
    sup.PID_DIR.mkdir(parents=True)
    marker = sup.PID_DIR / "987654.pid"
    marker.write_text("987654")
    def denied(*args):
        raise PermissionError("probe denied")
    monkeypatch.setattr(sup.os, "kill", denied)
    assert sup.current()["pids"] == [987654]
    assert sup.clean_stale() == []
    assert marker.exists()


def test_启动失败与日志尾部不泄露路径或密钥(sup, monkeypatch, tmp_path):
    secret = "synthetic-sensitive-value-123"
    monkeypatch.setenv("SAMPLE_API_KEY", secret)
    monkeypatch.setenv("FV_KEY_VOLC", "volc-sensitive-test-value")
    blocker = tmp_path / "blocked"
    blocker.write_text("file")
    monkeypatch.setattr(sup, "RUN_DIR", blocker / "run")
    result = sup.start()
    assert result["ok"] is False
    assert str(tmp_path) not in result["message"]
    sup.LOG_DIR.mkdir(parents=True)
    sup.WORKER_LOG.write_text(f"error /Users/private-owner/unrelated/model.bin key={secret} other=volc-sensitive-test-value")
    tail = sup._log_tail()
    assert "private-owner" not in tail and secret not in tail
    assert "volc-sensitive-test-value" not in tail
    assert "[本机路径]" in tail


def test_守护配置损坏与写入中断保持关闭或旧配置(monkeypatch, tmp_path):
    import worker_daemon as daemon
    import os
    monkeypatch.setattr(daemon, "DAEMON_CONFIG", tmp_path / "daemon.json")
    daemon.DAEMON_CONFIG.write_text('{"enabled":true,"desired":"broken"}')
    assert daemon.load_config() == {"enabled": False, "desired": 1}
    daemon.save_config(enabled=False, desired=2)
    with monkeypatch.context() as patch:
        def fail_replace(*args):
            raise OSError("injected replace failure")
        patch.setattr(os, "replace", fail_replace)
        with pytest.raises(OSError):
            daemon.save_config(enabled=True, desired=3)
    assert daemon.load_config() == {"enabled": False, "desired": 2}
    assert len(list(tmp_path.iterdir())) == 1


def test_显式清理只删已确认死亡且删除成功的登记(sup, monkeypatch, as_role):
    sup.PID_DIR.mkdir(parents=True)
    for pid in (987650, 987651):
        (sup.PID_DIR / f"{pid}.pid").write_text(str(pid))
    monkeypatch.setattr(sup, "_pid_alive", lambda pid: pid == 987651)
    before = as_role("admin").get("/api/worker/process")
    assert 987650 in before.json()["stale_pids"]
    assert (sup.PID_DIR / "987650.pid").exists(), "GET 不得悄悄删除登记"
    with monkeypatch.context() as patch:
        original_unlink = sup.Path.unlink
        def denied(path, *args, **kwargs):
            if path.name == "987650.pid":
                raise PermissionError("cleanup denied")
            return original_unlink(path, *args, **kwargs)
        patch.setattr(sup.Path, "unlink", denied)
        assert sup.clean_stale() == []
        assert (sup.PID_DIR / "987650.pid").exists()
    response = as_role("admin").post("/api/worker/process/clean-stale")
    assert response.status_code == 200, response.text
    assert not (sup.PID_DIR / "987650.pid").exists()
    assert (sup.PID_DIR / "987651.pid").exists()
    assert response.json()["pids"] == [987651]


def test_进程状态补充外部心跳但不授予停止权限(sup, monkeypatch, as_role):
    import socket
    from services.jobs_pkg import monitor
    hostname = socket.gethostname()
    monkeypatch.setattr(monitor.job_repo, "workers", lambda seconds: [
        {"pid": 987650, "host": hostname, "online": True},
        {"pid": 987650, "host": hostname, "online": True},
        {"pid": 987651, "host": hostname, "online": False},
        {"pid": 987652, "host": "other-host", "online": True},
    ])
    response = as_role("admin").get("/api/worker/process")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["count"] == 0 and data["pids"] == [] and data["running"] is False
    assert data["external_online_pids"] == [987650]
    assert data["total_observed_count"] == 1
    assert sup.stop_one(987650)["ok"] is False


def test_并发启动守护只创建一个线程(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from threading import Event
    from types import SimpleNamespace
    import worker_daemon as daemon

    entered, release = Event(), Event()
    created = []
    class FakeThread:
        alive = False
        def __init__(self, **kwargs):
            created.append(self)
        def is_alive(self):
            return self.alive
        def start(self):
            entered.set()
            assert release.wait(5)
            self.alive = True
    monkeypatch.setattr(daemon, "_THREAD", None)
    monkeypatch.setattr(daemon, "threading", SimpleNamespace(Thread=FakeThread))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(daemon.start_thread)
        try:
            assert entered.wait(5)
            second = pool.submit(daemon.start_thread)
            with pytest.raises(TimeoutError):
                second.result(timeout=0.1)
        finally:
            release.set()
        results = [first.result(timeout=5), second.result(timeout=5)]
    assert results == [True, False]
    assert len(created) == 1


def test_暂停守护后旧轮次不得再fork(sup, monkeypatch, tmp_path):
    import worker_daemon as daemon
    monkeypatch.setattr(daemon, "DAEMON_CONFIG", tmp_path / "daemon.json")
    daemon.save_config(enabled=True, desired=2)
    calls = []
    monkeypatch.setattr(sup, "_fork_workers", lambda **kwargs: calls.append(kwargs) or {"message": "test", "ok": True, "pids": [], "failed": []})
    saved = sup.pause_daemon_recovery()
    assert saved == {"enabled": False, "desired": 2}
    assert sup.start(count=2, guard_daemon=True)["pids"] == []
    assert calls == [], "暂停后旧一轮守护不得 fork"
    # 手动启动不受守护开关约束，重新开启守护仍可准入。
    sup.start(count=1)
    daemon.save_config(enabled=True, desired=2)
    sup.start(count=1, guard_daemon=True)
    assert len(calls) == 2


def test_暂停守护与fork准入共用短锁(sup, monkeypatch, tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import worker_daemon as daemon
    monkeypatch.setattr(daemon, "DAEMON_CONFIG", tmp_path / "daemon.json")
    daemon.save_config(enabled=True, desired=1)
    entered = threading.Event()
    release = threading.Event()
    saving = threading.Event()
    original_save = daemon.save_config
    def save(**kwargs):
        saving.set()
        return original_save(**kwargs)
    monkeypatch.setattr(daemon, "save_config", save)

    def fork(**kwargs):
        entered.set()
        assert release.wait(3)
        return {"procs": [], "failed": [], "since": 0}

    def await_beats(*args, **kwargs):
        # 心跳等待必须在锁外；暂停不能被漫长心跳等待阻塞。
        assert sup._LOCK.acquire(timeout=1)
        sup._LOCK.release()
        return {"ok": True, "pids": [], "failed": [], "message": "test"}

    monkeypatch.setattr(sup, "_fork_workers", fork)
    monkeypatch.setattr(sup, "_await_heartbeats", await_beats)
    with ThreadPoolExecutor(max_workers=2) as pool:
        start = pool.submit(sup.start, guard_daemon=True)
        assert entered.wait(3)
        pause = pool.submit(sup.pause_daemon_recovery)
        try:
            assert not saving.wait(0.2), "fork 尚未结束，暂停落盘必须等待同一把短锁"
        finally:
            release.set()
        assert start.result(timeout=3)["ok"]
        assert pause.result(timeout=3)["enabled"] is False


def test_守护旧轮次暂停后不产生虚假补起记录(sup, monkeypatch, tmp_path):
    import worker_daemon as daemon
    monkeypatch.setattr(daemon, "DAEMON_CONFIG", tmp_path / "daemon.json")
    daemon.save_config(enabled=True, desired=1)
    monkeypatch.setattr(daemon, "_STATE", {**daemon._STATE, "actions": [], "failures": 0})
    monkeypatch.setattr(daemon, "_notify_state", lambda online: None)
    monkeypatch.setattr(sup, "current", lambda: {"count": 0})
    original_start = sup.start
    def paused_start(**kwargs):
        assert kwargs["guard_daemon"] is True, "守护调用点必须走准入复查"
        sup.pause_daemon_recovery()
        return original_start(**kwargs)
    monkeypatch.setattr(sup, "start", paused_start)
    monkeypatch.setattr(sup, "_fork_workers", lambda **kwargs: pytest.fail("暂停后不得 fork"))
    daemon._tick()
    assert daemon._STATE["actions"] == []
    assert daemon._STATE["failures"] == 0


def test_停止受管进程立即标离线不闪现外部运行中(sup, monkeypatch, as_role):
    import socket
    from repositories.jobs import jobs as job_repo

    pid = 776655
    host = socket.gethostname()
    wid = f"{host}:{pid}:teststop"
    sup._write_pid_file(pid)
    job_repo.heartbeat(wid, pid, None, "v1")
    monkeypatch.setattr(sup, "_pid_alive", lambda p: False if p == pid else False)
    monkeypatch.setattr(sup, "_reap", lambda p: None)

    res = sup.stop_one(pid)
    assert res["ok"] is True

    proc = as_role("admin").get("/api/worker/process").json()
    assert pid not in proc["pids"]
    assert pid not in proc["external_online_pids"]
    assert proc["external_online_count"] == 0


def test_PID离线只更新本机新鲜行与兼容镜像(sup, monkeypatch):
    import socket

    from config import WORKER_ONLINE_SECONDS
    from db import get_conn
    from repositories.jobs import jobs

    host = socket.gethostname()
    pid = 776656
    old = f"{host}:{pid}:old"
    remote = f"other-machine:{pid}:live"
    live = f"{host}:{pid}:live"
    job_id = jobs.create({"project_id": None, "capability": "video", "kind": "video_local",
                          "execution_mode": "local", "provider_code": "mock", "model_code": "mock"})["id"]
    jobs.heartbeat(old, pid, job_id, "v1")
    jobs.heartbeat(remote, pid, job_id, "v1")
    jobs.heartbeat(live, pid, job_id, "v1")
    with get_conn() as conn:
        conn.execute("UPDATE worker_node SET heartbeat_at = datetime('now','localtime','-2 days') WHERE worker_id = ?", (old,))
        old_at = conn.execute("SELECT heartbeat_at FROM worker_node WHERE worker_id = ?", (old,)).fetchone()[0]
    jobs.mark_offline(pid=pid, host=host)
    try:
        nodes = {row["worker_id"]: row for row in jobs.workers(WORKER_ONLINE_SECONDS)}
        assert not nodes[live]["online"] and nodes[live]["current_job_id"] is None
        assert nodes[remote]["online"] and nodes[remote]["current_job_id"] == job_id
        assert nodes[old]["heartbeat_at"] == old_at and nodes[old]["current_job_id"] == job_id
        mirror = jobs.worker_state()
        assert mirror["worker_id"] == live and mirror["current_job_id"] is None
        assert mirror["heartbeat_at"] == nodes[live]["heartbeat_at"]
        # 旧库只有镜像时，同样立即离线。
        jobs.mark_offline(worker_id=remote)
        with get_conn() as conn:
            conn.execute("DELETE FROM worker_node WHERE worker_id = ?", (live,))
            conn.execute("UPDATE worker_state SET heartbeat_at = datetime('now','localtime'), current_job_id = ?", (job_id,))
        jobs.mark_offline(worker_id=live)
        assert jobs.worker_state()["current_job_id"] is None
        from services.jobs_pkg import monitor
        # 门面重载测试可重建 jobs 单例，隔离应直接作用在状态服务的引用上。
        monkeypatch.setattr(monitor.job_repo, "workers", lambda _window, *, conn: [])
        assert not monitor.worker_status()["online"]
        assert jobs.get(job_id)["status"] == "queued"
    finally:
        with get_conn() as conn:
            conn.execute("DELETE FROM worker_node WHERE worker_id IN (?, ?, ?)", (old, remote, live))
            conn.execute("DELETE FROM worker_state WHERE worker_id IN (?, ?, ?)", (old, remote, live))
            conn.execute("DELETE FROM job WHERE id = ?", (job_id,))


@pytest.mark.parametrize("first", ["startup", "daemon"])
def test_自动启动和守护共享原子准入(sup, monkeypatch, tmp_path, first):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    import worker_daemon as daemon

    monkeypatch.setattr(daemon, "DAEMON_CONFIG", tmp_path / "daemon.json")
    daemon.save_config(enabled=True, desired=1)
    registered = []
    awaiting = Event()
    finish = Event()

    def fork(**kwargs):
        registered.extend(range(kwargs["count"]))
        return {"procs": [], "failed": [], "since": ""}

    def heartbeat(*args, **kwargs):
        awaiting.set()
        assert finish.wait(timeout=5)
        return {"ok": True, "pids": [101], "failed": [], "message": "started"}

    monkeypatch.setattr(sup, "current", lambda: {"count": len(registered)})
    monkeypatch.setattr(sup, "_fork_workers", fork)
    monkeypatch.setattr(sup, "_await_heartbeats", heartbeat)
    modes = {"startup": {"only_if_empty": True}, "daemon": {"guard_daemon": True}}
    second = "daemon" if first == "startup" else "startup"
    with ThreadPoolExecutor(max_workers=2) as pool:
        initial = pool.submit(sup.start, **modes[first])
        try:
            assert awaiting.wait(timeout=2)
            later = pool.submit(sup.start, **modes[second])
            assert later.result(timeout=2)["skipped"]
        finally:
            finish.set()
    assert initial.result()["ok"] and len(registered) == 1


@pytest.mark.parametrize("failure", [False, True])
def test_环境变量启动Worker且启动失败不阻塞API(monkeypatch, failure):
    import main
    import worker_daemon
    import worker_supervisor

    monkeypatch.setenv("FASTVIDEO_AUTO_START_WORKER", "1")
    monkeypatch.setattr(worker_daemon, "start_thread", lambda: None)
    callbacks = []
    calls = []
    warnings = []

    class DeferredThread:
        def __init__(self, *, target, name, daemon):
            assert name == "worker-auto-start" and daemon
            self.target = target

        def start(self):
            callbacks.append(self.target)

    def start(**kwargs):
        calls.append(kwargs)
        if failure:
            raise OSError("worker unavailable")
        return {"ok": True}

    # 测试库的 PID 目录看不到同仓现役 Worker。隔离启动前的清理，禁止扫描并停止宿主进程。
    # 清理本身由 test_worker_fleet 的模拟进程表与信号断言覆盖。
    def cleanup(*, timeout):
        calls.append({"cleanup_timeout": timeout})
        return []

    monkeypatch.setattr(main.threading, "Thread", DeferredThread)
    monkeypatch.setattr(worker_supervisor, "stop_unmanaged", cleanup)
    monkeypatch.setattr(worker_supervisor, "start", start)
    monkeypatch.setattr(main.get_logger("fastvideo.main"), "warning", lambda *args: warnings.append(args))
    app = main.create_app()
    assert app is not None and not calls and len(callbacks) == 1
    callbacks[0]()
    assert calls == [{"cleanup_timeout": 4.0}, {"count": 1, "only_if_empty": True}]
    assert any("worker_auto_start_failed" in args[0] for args in warnings) == failure


def test_停止信号被拒绝保留PID与在线心跳(sup, monkeypatch):
    import socket

    from repositories.jobs import jobs

    pid = 776657
    worker_id = f"{socket.gethostname()}:{pid}:denied"
    path = sup._write_pid_file(pid)
    jobs.heartbeat(worker_id, pid, None, "v1")
    monkeypatch.setattr(sup, "_pid_alive", lambda _: True)

    monkeypatch.setattr(sup, "_matches_worker", lambda *_: True)

    def deny(pid, sig):
        assert sig == signal.SIGTERM
        raise PermissionError

    monkeypatch.setattr(sup.os, "kill", deny)
    try:
        result = sup.stop_one(pid)
        assert not result["ok"]
        assert path.exists()
        assert jobs.worker_state()["worker_id"] == worker_id
        from config import WORKER_ONLINE_SECONDS
        assert next(n for n in jobs.workers(WORKER_ONLINE_SECONDS) if n["worker_id"] == worker_id)["online"]
    finally:
        from db import get_conn
        with get_conn() as conn:
            conn.execute("DELETE FROM worker_state WHERE worker_id = ?", (worker_id,))
            conn.execute("DELETE FROM worker_node WHERE worker_id = ?", (worker_id,))


def test_force_stop_kills_owned_model_group(sup, tmp_path):
    """worker 卡在模型启动后，组内模型及孙进程都忽略 TERM。"""
    import subprocess

    ready = tmp_path / "model-pids"
    sup.PID_DIR.mkdir(parents=True)
    model = (
        "import os, signal, subprocess, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open({str(ready)!r}, 'w').write(f'{{os.getpid()}} {{child.pid}}')\n"
        "time.sleep(30)"
    )
    # 走 worker 的实际启动路径。卡住日志泵以复现监督进程必须强停的情况。
    script = (
        "import io, signal, sys, time\nfrom pathlib import Path\nimport worker\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "worker._pump = lambda *args, **kwargs: time.sleep(30)\n"
        f"spec = worker.runners.RunSpec('local', [sys.executable, '-c', {model!r}], "
        f"Path({str(tmp_path)!r}), [], 'video', {{}})\n"
        "worker._run_spec({'id':1}, spec, io.StringIO(), 'test', {})"
    )
    proc = subprocess.Popen([sys.executable, "-c", script], start_new_session=True, env=sup._worker_env())
    sup._LAUNCHED[proc.pid] = proc
    sup._write_pid_file(proc.pid)
    pgid = None
    try:
        deadline = time.monotonic() + 5
        while not (ready.exists() and ready.read_text()) and time.monotonic() < deadline:
            time.sleep(0.03)
        pgid, grandchild = map(int, ready.read_text().split())
        assert os.getpgid(grandchild) == pgid
        assert sup.stop_one(proc.pid, timeout=0.1)["ok"]
        deadline = time.monotonic() + 3
        while any(_kill0(pid) for pid in (pgid, grandchild)) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _kill0(pgid) and not _kill0(grandchild)
    finally:
        if pgid and _kill0(pgid):
            os.killpg(pgid, signal.SIGKILL)
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def test_force_stop_ignores_foreign_session_group(sup):
    import subprocess

    stranger = _spawn_sleeper(sup)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                            start_new_session=True)
    sup._LAUNCHED[proc.pid] = proc
    sup._write_pid_file(proc.pid)
    (sup.PID_DIR / f"{proc.pid}.pgid").write_text(str(stranger.pid))
    # 暂停 worker，保证 TERM 的待处理状态持续到强停。
    os.kill(proc.pid, signal.SIGSTOP)
    try:
        result = sup.stop_one(proc.pid, timeout=0)
        assert result["ok"], result
        assert stranger.poll() is None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        stranger.kill()
        stranger.wait()


@pytest.mark.parametrize("mismatch", ["time", "token", "script", "legacy", "unknown"])
def test_worker_registration_never_signals_a_reused_pid(sup, monkeypatch, mismatch):
    pid = 934512
    script = sup.BASE_DIR / "worker.py"
    original = ("start", f"python {script} --supervisor-id original")
    monkeypatch.setattr(sup, "_process_identity", lambda _: original)
    marker = sup._write_pid_file(pid, "" if mismatch == "legacy" else "original")
    identity = {
        "time": ("other", original[1]),
        "token": ("start", f"python {script} --supervisor-id other"),
        "script": ("start", f"editor {script} --supervisor-id original"),
        "legacy": ("start", "python /tmp/other.py"),
        "unknown": None,
    }[mismatch]
    monkeypatch.setattr(sup, "_process_identity", lambda _: identity)
    monkeypatch.setattr(sup, "_pid_alive", lambda _: True)
    monkeypatch.setattr(sup.os, "kill", lambda *_: pytest.fail("禁止向复用的 PID 发信号"))
    assert not sup.stop_one(pid, timeout=0)["ok"]
    assert marker.exists()
    if mismatch == "unknown":
        assert sup.clean_stale() == [] and marker.exists()
    else:
        assert sup.current()["count"] == 0 and sup.current()["stale_pids"] == [pid]
        assert sup.clean_stale() == [pid] and not marker.exists()


def test_worker_stop_rechecks_identity_before_force(sup, monkeypatch):
    pid = 923456
    identity = ("start", f"python {sup.BASE_DIR}/worker.py --supervisor-id original")
    monkeypatch.setattr(sup, "_process_identity", lambda _: identity)
    sup._write_pid_file(pid, "original")
    monkeypatch.setattr(sup, "_pid_alive", lambda _: True)
    signals = []

    def replace_after_term(target, sig):
        signals.append((target, sig))
        monkeypatch.setattr(sup, "_process_identity", lambda _: ("other", identity[1]))

    monkeypatch.setattr(sup.os, "kill", replace_after_term)
    assert not sup.stop_one(pid, timeout=0)["ok"]
    assert signals == [(pid, signal.SIGTERM)]


def test_registered_worker_verifies_after_api_restart(sup, monkeypatch):
    monkeypatch.setattr(sup, "_heartbeat_written_since", lambda *a, **kw: True)
    result = sup.start()
    assert result["ok"], result
    pid = result["pids"][0]
    proc = sup._LAUNCHED.pop(pid)
    try:
        assert sup._matches_worker(pid, sup._registration(pid)) is True, sup._process_identity(pid)
        assert sup.current()["pids"] == [pid]
        assert sup.stop_one(pid, timeout=5)["ok"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
