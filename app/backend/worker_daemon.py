"""worker 守护：API 进程里的一个看门狗线程，按需把掉的 worker 拉回来（0049）。

**为什么放在 API 进程里而不是 launchd/systemd**：网页上要能开关它。系统级守护
装一次就固定了，没法从界面「今天先别守」；而且跨平台要维护两套配置文件。
代价要说清楚：**API 挂了，守护也停**——这是这一层的已知边界，不是疏忽。

三条纪律，与这个模块想解决的问题绑在一起：

1. **只在"确实该守"时守**。守护是 opt-in（配置存在且 `enabled`），默认关。
   让人在不知情的情况下多了个会自动起进程的东西，比没有守护更糟。

2. **守的是"数量"，不是"某个 pid"**。人可能开了 3 个 worker，其中一个挂了，
   该做的是补回 1 个，而不是把剩下 2 个也重启。所以目标是"在线数 ≥ 期望数"。

3. **每次动作留痕**。补起来、放弃补、因为停了作业而不敢补——三种都要记，
   否则"守护到底干了什么"只能靠猜。记录进 `notifications`（0049 的表），
   与第 3 个需求（通知用户）共用同一条链路。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import TypedDict
import os
import tempfile

from config import WORKER_STATE_DIR
from log import get_logger

logger = get_logger("fastvideo.worker_daemon")

# 守护配置存哪：`data/run/daemon.json`。
# 为什么不进库：它是**这台机器**的运行态配置（开不开守护、几个 worker），
# 与 `worker_limit` 那种"全局设置"不是一个层级；而且守护线程本身要在库可用
# 之前就能读到它（迁移期间也要工作），文件比表少一层依赖。
DAEMON_CONFIG = WORKER_STATE_DIR / "run" / "daemon.json"

# 检查间隔。为什么是 15 秒：worker 心跳 2 秒一次，`WORKER_ONLINE_SECONDS`
# 是 20 秒判离线。取 15 秒意味着"判离线之前不会重复检查"，又不会让人等太久。
# 这个数字与 `config.WORKER_ONLINE_SECONDS` 绑在一起，改了那边要复核这里。
CHECK_INTERVAL = 15.0

# 连续失败多少次后停下来不再硬试。为什么要有：环境坏了（缺权重、缺解释器）
# 时守护会每 15 秒起一个又崩一个，日志瞬间被刷满，而且掩盖了真正的原因。
# 停下来并把原因记进通知，比无限重试诚实。
MAX_FAILURES = 3

_CONFIG_LOCK = threading.RLock()
_THREAD_LOCK = threading.Lock()

_STOP = threading.Event()
_THREAD: threading.Thread | None = None
class _DaemonState(TypedDict):
    started_at: str | None
    last_check: str | None
    last_error: str
    failures: int
    recovered: int
    actions: list[dict[str, str]]


_STATE: _DaemonState = {"started_at": None, "last_check": None, "last_error": "",
          "failures": 0, "recovered": 0, "actions": []}


def load_config() -> dict:
    """读守护配置。文件不存在／坏了都返回"关闭"，绝不默认开启。"""
    try:
        raw = DAEMON_CONFIG.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return {"enabled": False, "desired": 1}
    if not isinstance(data, dict):
        return {"enabled": False, "desired": 1}
    desired = data.get("desired", 1)
    enabled = data.get("enabled", False)
    if type(desired) is not int or not 0 <= desired <= 8 or type(enabled) is not bool:
        return {"enabled": False, "desired": 1}
    return {"enabled": enabled, "desired": desired}


def save_config(*, enabled: bool, desired: int) -> dict:
    if type(enabled) is not bool or type(desired) is not int or not 0 <= desired <= 8:
        raise ValueError("守护配置应为开关与 0—8 的整数")
    cfg = {"enabled": enabled, "desired": desired}
    with _CONFIG_LOCK:
        DAEMON_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".daemon-", dir=DAEMON_CONFIG.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(name, DAEMON_CONFIG)
        finally:
            Path(name).unlink(missing_ok=True)
    return cfg


def _record(action: str, detail: str, *, level: str = "warn") -> None:
    """记一条守护动作。进内存环形缓冲（给接口看）**并**尝试写通知表。

    写通知失败不能影响守护本身——一句日志写不进去不该让自动拉起停摆。
    """
    import worker_supervisor as sup
    detail = sup.public_message(detail)
    _STATE["actions"] = ([{"at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "action": action, "detail": detail}]
                         + _STATE["actions"])[:30]
    try:
        import notifications
        notifications.emit(
            kind="worker_daemon",
            # `level` 由调用方给。**原来这里是 `"warn" if action !=
            # "recovered"`**：全仓四个调用点没有一个传 `action="recovered"`，
            # 于是连「已补起」这条**成功**记录也一直按 warn 发出去
            # （2026-11-10 审计）。判据挂在一个不存在的取值上＝死分支。
            level=level,
            title=f"守护：{action}",
            body=detail,
            # 守护动的是整台机器的进程，不是某个项目，所以收件人是
            # "有 system:config 的人"——他们才是该知道的人。
            audience="config_admins",
        )
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        logger.debug("daemon_notify_skip err=%s", type(exc).__name__)


def _notify_state(online: int) -> None:
    """按当前在线数发/清掉线通知。三态：

    * `online > 0` → 清掉旧的掉线通知（worker 回来了）
    * `online == 0` 且队列有活 → 通知受影响的项目（需求原话那句）
    * `online == 0` 且队列空 → 什么都不做（没人被影响，不打扰）

    读队列失败时宁可**不发**：发一条"可能有人受影响"的模糊提醒，
    比漏发更消耗信任——人点进去发现没事，下次就不看了。
    """
    try:
        import worker_notice
        if online > 0:
            worker_notice.resolve_offline()
            return
        queued = sum(worker_notice.queued_by_project().values())
        sent = worker_notice.notify_offline(online=online, queued_total=queued)
        if sent:
            _record("通知掉线", f"队列有 {queued} 条在等，已通知 {len(sent)} 个项目")
    except (sqlite3.Error, OSError, ValueError, RuntimeError) as exc:
        _STATE["last_error"] = f"通知失败：{type(exc).__name__}"
        logger.warning("daemon_notify_state_failed err=%s", type(exc).__name__)


def _tick() -> None:
    """一轮检查。**只有一处会起进程**，其余分支都只记录。"""
    import worker_supervisor as sup

    cfg = load_config()
    _STATE["last_check"] = time.strftime("%Y-%m-%d %H:%M:%S")

    state = sup.current()
    online = state["count"]
    desired = cfg["desired"]

    # **通知必须在"守没守"这个判断之前**（2026-11-10 复核修）。
    #
    # 原来这里先 `if not cfg["enabled"]: return`，再 `_notify_state()`——
    # 而守护**默认就是关的**（opt-in）。结果是：
    # worker 掉了、队列里还排着活、受影响的项目**一条通知都收不到**，
    # 除非有人先去把守护打开。等于"worker 掉线要通知项目成员"这条需求
    # 在默认配置下完全不工作。
    #
    # 这两件事本来就是独立的：
    #   * 守护 = 要不要**自动拉起**（opt-in，默认关）
    #   * 通知 = 队列停了要**告诉人**（无论谁去拉，都该通知）
    # 我上一版甚至把这句话写进了注释（"无论守护开没开都要做"），
    # 但代码把它放在了早退之后——注释成了空话。实测确认：
    # 守护关闭时 `_tick()` 后通知表 0 条，而队列里确实有 1 条在等。
    _notify_state(online)

    # 清理过期通知。**与"守不守"无关**（同 `_notify_state` 的理由：表是这张表，
    # 增长不增长跟守护开没开没关系）。`prune()` 自己每小时最多真跑一次，
    # 所以放在这条每 15 秒的路径上不会变成写放大。
    try:
        import notifications
        notifications.prune()
    except (sqlite3.Error, OSError, ValueError) as exc:
        logger.debug("daemon_prune_skip err=%s", type(exc).__name__)

    if not cfg["enabled"]:
        return                       # 守护关着：到此为止，不自动拉起

    if online >= desired:
        _STATE["failures"] = 0      # 恢复正常就清零，否则一次故障会永久卡住
        return

    if _STATE["failures"] >= MAX_FAILURES:
        return                       # 已经放弃，等人处理（见 check() 的 exposed）

    need = desired - online
    result = sup.start(count=need, guard_daemon=True)
    if result.get("skipped"):
        return                       # 已暂停的旧轮次，不伪造补起或失败留痕
    if result["ok"]:
        _STATE["failures"] = 0
        _STATE["recovered"] += len(result.get("pids") or [])
        _record("已补起", f"在线 {online} → {desired}，"
                          f"新起 PID {'、'.join(map(str, result['pids']))}",
                level="info")
    else:
        # 2026-11-10 审计修的真 bug：`start()` 的契约写明「部分成功时
        # `pids` 给出真的那几个」（见 `worker_supervisor.start` 的文档），
        # 而失败分支原来**一次都不读 `pids`**，只看 `ok is False`。
        # 于是最常见的一类真实故障——期望 3 个、每轮只起来 2 个——
        # 三个数字同时说谎：
        #   * `recovered` 不增 → 界面「累计已补 X 次」少算，人以为守护没干事；
        #   * `failures` 照增 → 连续 3 轮就「放弃自动拉起」，
        #     而那只差 1 个的缺口**再也不会补**（上面那个 return 之后就没了）；
        #   * `online` 是对的，面板于是红着说「守护失效」，
        #     其实守护稳定维持着 desired-1 个。
        # 判据按**这一轮有没有净增量**：补上了几个就算有进展，
        # `failures` 归零、`recovered` 照加；一个都没补上才算连续失败。
        got = len(result.get("pids") or [])
        if got:
            _STATE["recovered"] += got
            _STATE["failures"] = 0
            _STATE["last_error"] = result["message"]
            _record("部分补起",
                    f"要 {need} 个、起来 {got} 个（PID "
                    f"{'、'.join(map(str, result['pids']))}），"
                    f"仍差 {desired - online - got} 个：{result['message']}")
            return
        _STATE["failures"] += 1
        _STATE["last_error"] = result["message"]
        # 第 MAX_FAILURES 次失败才报"放弃"，前几次只记 warn——
        # 偶发失败（迁移正好在跑）不该立刻升级成"需要人处理"。
        if _STATE["failures"] >= MAX_FAILURES:
            _record("放弃自动拉起",
                    f"连续 {MAX_FAILURES} 次没起来，停止重试以免刷爆日志。"
                    f"最后一次：{result['message']}")
        else:
            _record("补起失败", result["message"])


def _loop() -> None:
    while not _STOP.is_set():
        try:
            _tick()
        except Exception as exc:            # 守护线程绝不能因为一句异常就死
            # 2026-11-10 审计修的真 bug：原来这里只写 `last_error`，
            # **不计 `failures`**。于是一句反复抛出的异常（例如起进程时
            # 目录不可写）永远走不到 `MAX_FAILURES`，也就永远不会发
            # 「放弃自动拉起」那条通知，`actions` 一直是 0 条、
            # `exposed` 一直是 False —— 界面渲染成绿色的「守护中」，
            # 实际每 15 秒重试一次同一个失败、无界地造野进程。
            # `last_error` 虽然在 API 响应里，但 `frontend/js` 全仓
            # 没有一处渲染它，所以这个失败对操作者完全不可见。
            _STATE["last_error"] = f"守护轮次失败：{type(exc).__name__}"
            _STATE["failures"] += 1
            logger.warning("daemon_tick_failed failures=%d err=%s",
                           _STATE["failures"], _STATE["last_error"])
            try:
                if _STATE["failures"] >= MAX_FAILURES:
                    _record("放弃自动拉起",
                            f"连续 {MAX_FAILURES} 次检查抛异常，停止重试以免"
                            f"无界刷进程。最后一次：{_STATE['last_error']}")
                else:
                    _record("守护检查异常", _STATE["last_error"])
            except (sqlite3.Error, ValueError, RuntimeError):
                pass      # 记账本身再坏也不能让守护线程死
        _STOP.wait(CHECK_INTERVAL)


def start_thread() -> bool:
    """起守护线程（幂等：已在跑就返回 False）。API 启动时调一次。"""
    global _THREAD
    with _THREAD_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return False
        _STOP.clear()
        _THREAD = threading.Thread(target=_loop, name="worker-daemon", daemon=True)
        _THREAD.start()
        _STATE["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        return True


def stop_thread() -> None:
    _STOP.set()


def check(*, process_state: dict | None = None) -> dict:
    """给界面看的守护状态。**不改任何东西**——改是 `_tick` 的事。

    `exposed` 是这里最该被读懂的一句：守护停了、或已放弃重试时，
    "有守护"这件事就不成立了。界面必须据此把话说清楚，
    不能因为配置文件里 enabled=true 就一直显示"守护中"。
    """
    import worker_supervisor as sup
    cfg = load_config()
    state = process_state if process_state is not None else sup.current()
    running = _THREAD is not None and _THREAD.is_alive()
    return {
        "enabled": cfg["enabled"],
        "desired": cfg["desired"],
        "online": state["count"],
        "pids": state["pids"],
        "thread_alive": running,
        "failures": _STATE["failures"],
        "recovered": _STATE["recovered"],
        "last_check": _STATE["last_check"],
        "last_error": sup.public_message(_STATE["last_error"]),
        "started_at": _STATE["started_at"],
        "actions": [{**item, "detail": sup.public_message(item["detail"])} for item in _STATE["actions"]],
        # 关键判定：真的在守吗
        "exposed": (not cfg["enabled"]) or (not running)
                   or (_STATE["failures"] >= MAX_FAILURES),
        "check_interval_seconds": CHECK_INTERVAL,
    }
