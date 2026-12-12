"""受管 worker 在自己的 session 内为每次模型／后处理调用分配独立进程组。"""
import fcntl
import os
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path

GROUP_DIR_ENV = "FASTVIDEO_WORKER_GROUP_DIR"


@contextmanager
def _registry(directory: Path, worker_pid: int):
    # fork + 公布 PGID 与监督进程的强停互斥。一个 worker 同时只跑一条命令。
    with (directory / f"{worker_pid}.pgid").open("a+") as record:
        fcntl.flock(record, fcntl.LOCK_EX)
        record.seek(0)
        yield record


def spawn(argv, **kwargs):
    directory = os.environ.get(GROUP_DIR_ENV)
    if not directory:
        return subprocess.Popen(argv, start_new_session=True, **kwargs)
    pid = os.getpid()
    if os.getsid(0) != pid:
        raise OSError("受管 worker 缺少独立会话")
    with _registry(Path(directory), pid) as record:
        _kill_recorded_group(pid, record.read())
        proc = subprocess.Popen(argv, process_group=0, **kwargs)
        try:
            record.truncate(0)
            record.write(str(proc.pid))
            record.flush()
        except OSError:
            # 登记失败时仍握着未回收的子进程，PID 不会复用。
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        return proc


def _kill_recorded_group(worker_pid: int, value: str):
    if not value:
        return
    if not value.isdecimal():
        raise OSError("作业进程组登记损坏")
    pgid = int(value)
    if pgid <= 1 or pgid == worker_pid:
        raise OSError("作业进程组登记无效")
    try:
        os.killpg(pgid, 0)
        try:
            session = os.getsid(pgid)
        except ProcessLookupError:
            # 组长已经退出，仍需从活着的组员复核会话归属。
            rows = subprocess.check_output(["ps", "-axo", "pid=,pgid="], text=True, timeout=3)
            for row in rows.splitlines():
                member, group = map(int, row.split())
                if group != pgid:
                    continue
                try:
                    session = os.getsid(member)
                    if os.getpgid(member) == pgid:
                        break
                except ProcessLookupError:
                    continue
            else:
                return
        if session == worker_pid:
            os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def force_stop(directory: Path, pid: int, verified):
    with _registry(directory, pid) as record:
        if not verified():
            raise PermissionError("worker 身份已变化")
        _kill_recorded_group(pid, record.read())
        if not verified():
            raise PermissionError("worker 身份已变化")
        os.kill(pid, signal.SIGKILL)
