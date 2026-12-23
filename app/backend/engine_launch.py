"""本机服务型引擎的「启动」动作（2026-11-11 加）。

它要解决的问题很小：运行监控/引擎列表里两台本机服务显示「连不上」，
人得离开页面、去终端或启动台把它拉起来、再回来点探测。既然平台本身
就跑在这台机器上（`run.sh` 默认 `HOST=127.0.0.1`），这个来回可以省掉。

**这不是一个通用的「执行命令」接口**，边界比功能重要：

1. **配方是常量，不是数据。** 命令写死在 `RECIPES` 里，按 `engine_code` 查表。
   绝不接受从请求里传来的可执行路径或参数——`0040_engine_instance.sql:34`
   那句「地址或可执行入口这一格会变成任意命令的注入口（CR-001 明令禁止）」
   是这条模块存在的理由。加一个新引擎要改代码 + 过 review，不能靠改库。
2. **只认回环来源。** 平台支持 `FASTVIDEO_HOST=0.0.0.0` 开放到局域网；
   那种部署下「点一下按钮在你机器上起进程」必须挡住。判法与
   `routers/auth.py` 的登录限速取 client.host 同一套。
3. **先探再起。** 端口已经在答话就直接拒绝，一条命令也不执行——
   重复点击不该起第二个进程（`ollama serve` 会真的去抢 11434）。
4. **起完要复探。** 「进程拉起来了」与「端口答话了」是两件事：
   Draw Things 的 API Server 是应用内开关，默认关；应用起来照样连不上。
   这一层要如实分开报，不能拿 exit code 0 当「能用了」。
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import engines
from log import get_logger as _get_logger

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def local_instance(row) -> bool:
    """回环也可能是云主机隧道。旧版无部署信息的本机实例保留控制能力。"""
    provider = row["cloud_provider"]
    if provider == "manual" and (row["external_instance_id"] or row["gpu_name"] or row["vram_gb"]
                                 or row["hourly_price_micros"] is not None):
        return False
    return provider in {"manual", "local"} and is_local_endpoint(row["endpoint"])


def is_local_endpoint(endpoint: str) -> bool:
    """判断实例端点是否指向本机回环地址；远程/云端隧道节点禁止触发本机进程启停。"""
    try:
        host = (urllib.parse.urlparse((endpoint or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOCAL_HOSTS

_audit_log = _get_logger(__name__)

# 启动配方。键是 engines.SERVICE_ENGINES 里的 engine_code，值是固定命令。
#
# 为什么三种形式各不相同：
#   * Draw Things 只有 .app，`open -a` 是唯一入口；而且它有幂等性——
#     应用已经在跑时执行它只是把窗口提到前台，不会起第二个实例。
#   * Ollama 在开发机上常见的是 Homebrew 版（`/opt/homebrew/bin/ollama`），
#     没有 .app 可开，只能 `ollama serve`。它是**非幂等**的（已在跑时
#     再跑一次会抢 11434 报 address in use），所以这一支的重复点击风险
#     由上面第 3 条「先探再起」兜住，而不是靠命令自己。
#   * ComfyUI 是 Electron 外壳（Comfy Desktop.app），本体跑在壳里，
#     所以同样只有 `open -a`；幂等性与 Draw Things 一致。它的差异在**等待**：
#     首次启动要下载本体与模型，6 秒远远不够（见那一条的 note）。
RECIPES: dict[str, dict] = {
    "draw_things": {
        "argv": ["open", "-a", "Draw Things"],
        "label": "Draw Things 应用",
        "app_name": "Draw Things",
        "process_keyword": "drawthings",
        "process_keywords": ["drawthings", "draw things", "draw_things", "drawthing"],
        # 起完之后需要人做的事：这些不是失败，是产品本身的形状。
        "note": "Draw Things 的 API Server 要在应用内设置里手动开启（默认关）。"
                "应用起来了但端口不答话，通常是这个开关没打开。",
    },
    "ollama": {
        "argv": ["ollama", "serve"],
        "label": "ollama serve",
        "process_keyword": "ollama",
        "process_keywords": ["ollama"],
        "note": "",
    },
    # ComfyUI 是第三种形状：装的是 Electron 外壳（`/Applications/Comfy Desktop.app`），
    # 里面才跑 ComfyUI 本体，所以入口只有 `open -a`，没有可执行文件可跑。
    # 与 Draw Things 同为幂等（已在跑时只是提到前台），与 Ollama 不同。
    #
    # `WAIT_SECONDS` 那 6 秒对它是**不够**的——首次启动要下载 ComfyUI 本体与模型，
    # 之后也要几十秒才 listen。所以这条的 note 必须把"起来≠答话"说清楚，
    # 否则人点了按钮、看到「已启动但没答话」会以为坏了。这个不对称是有意的：
    # 把全局等待抬到几分钟会让另外两档每次点按钮都白等。
    "comfyui": {
        "argv": ["open", "-a", "Comfy Desktop"],
        "label": "Comfy Desktop",
        "app_name": "Comfy Desktop",
        "process_keyword": "comfy",
        "process_keywords": ["comfy", "comfyui", "comfy desktop"],
        "note": "ComfyUI 在 Electron 外壳里起，首次要下载本体与模型，可能几分钟。"
                "先在 Dock 里看它是否真的打开了界面，再回来点「探测」——"
                "外壳起来但服务没 listen，通常是它还在下载或卡在首启配置。",
    },
}

# 起完之后等多久再复探。本机服务从进程起来到 listen 一般在一两秒内；
# 给 6 秒是因为首次加载模型/大应用冷启动会慢一些，而人在按钮前面等
# 这个量级还能接受。等不到就如实说「起来了但没答话」。
WAIT_SECONDS = 6.0
POLL_EVERY = 0.4

# 允许的客户端来源。`::1` 是 IPv6 回环，macOS 上 127.0.0.1 有时会以它出现。
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost", ""})


@dataclass(frozen=True)
class LaunchResult:
    """一次启动尝试的结论。

    `started` 说的是「命令执行了且没报错」，**不是**「服务能用了」——
    后者看 `reachable`。界面必须把这两件事分开说，
    否则 exit code 0 会被读成「好了」。
    """

    ok: bool
    engine_code: str
    started: bool
    reachable: bool
    message: str


@dataclass(frozen=True)
class StopResult:
    """一次关闭尝试的结论。"""

    ok: bool
    engine_code: str
    stopped: bool
    message: str


def recipe_for(engine_code: str) -> dict | None:
    """这一档有没有启动配方。没有就返回 None——不猜、不兜底执行别的。"""
    return RECIPES.get(engine_code)


def _on_path(argv0: str) -> bool:
    """第一条命令在不在 PATH 上。起之前先判，能给出「没装」这种能动手的提示，
    而不是等 `subprocess` 抛 FileNotFoundError 让界面显示一串栈。"""
    if argv0.startswith("/"):
        return Path(argv0).exists()
    return shutil.which(argv0) is not None


def _already_answering(engine_code: str, endpoint: str) -> bool:
    """端口是不是已经在答话。用与列表同一个探测口径（短超时），
    避免「列表说连不上、启动却认为在跑」这种两套判据打架。"""
    status = engines.probe(engine_code, endpoint, fresh=True,
                           timeout=engines.LIST_TIMEOUT_SECONDS)
    # 字段叫 `state`（engines.EngineStatus），三档 ok/missing/unknown。
    # `unknown` 是「还没登记实例」那一档，不是「连不上」——但它同样说明
    # 这个端点现在没有东西在答话，所以只有 ok 才算已在跑。
    return status.state == "ok"


def launch(engine_code: str, endpoint: str) -> LaunchResult:
    """按配方启动这一档本机引擎，起完复探一次。

    调用方负责**权限与来源**两道校验（见 `routers/model_center.py`）：
    这个函数只做「按配方执行 + 复探」，把鉴权混进来会让它难测也不好复用。
    """
    recipe = recipe_for(engine_code)
    if recipe is None:
        return LaunchResult(False, engine_code, False, False,
                            f"{engine_code} 没有内置启动配方：平台不会执行"
                            "未登记的命令。要支持请改 engine_launch.RECIPES 并过 review。")

    # 第 3 条边界：已经在跑就别再起一个。
    if _already_answering(engine_code, endpoint):
        return LaunchResult(True, engine_code, False, True,
                            "服务已经在答话，没有重复启动。若状态看着不对，"
                            "直接点「探测」复查即可。")

    argv = recipe["argv"]
    if not _on_path(argv[0]):
        return LaunchResult(False, engine_code, False, False,
                            f"找不到 {recipe['label']}（{argv[0]} 不在 PATH 上）。"
                            "请先安装，或手动启动后回来点探测。")

    try:
        # `start_new_session=True`：把子进程放进自己的会话，API 进程重启或
        # 退出时不会顺带把它杀掉——人拉起来的是要长期驻留的服务。
        # stdout/stderr 不接管道：`ollama serve` 会一直往终端写日志，
        # 接 pipe 又没人读，写满缓冲区后进程会卡住（比不启动更糟）。
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as exc:
        return LaunchResult(False, engine_code, False, False,
                            f"启动 {recipe['label']} 失败：{exc}")

    # 第 4 条边界：起完之后复探，把「起来了」和「答话了」分开报。
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(POLL_EVERY)
        if _already_answering(engine_code, endpoint):
            return LaunchResult(True, engine_code, True, True,
                                f"已启动 {recipe['label']}，端口开始答话。")

    note = recipe["note"]
    msg = (f"已启动 {recipe['label']}，但 {WAIT_SECONDS:.0f} 秒内端点没有答话。")
    return LaunchResult(False, engine_code, True, False,
                        msg + ((" " + note) if note else
                               " 应用可能还在冷启动，稍后再点一次探测。"))


def _find_pid_by_port(port: int, keywords: list[str] | str) -> list[int]:
    """通过端口查找匹配关键词的进程 PID，绝不误杀无关进程。"""
    if isinstance(keywords, str):
        keywords = [keywords]
    kw_list = [k.lower() for k in keywords if k]
    try:
        out = subprocess.check_output(["lsof", "-ti", f":{port}"], text=True).strip()
        if not out:
            return []
        pids = [int(p) for p in out.splitlines() if p.strip()]
        matched = []
        for pid in pids:
            try:
                comm = subprocess.check_output(
                    ["ps", "-p", str(pid), "-o", "comm="], text=True
                ).strip().lower()
                args = subprocess.check_output(
                    ["ps", "-p", str(pid), "-o", "args="], text=True
                ).strip().lower()
                target_str = f"{comm} {args}"
                if any(k in target_str for k in kw_list):
                    matched.append(pid)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                _audit_log.debug("_find_pid_by_port_fallback error=%s", type(exc).__name__)
                pass
        return matched
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        _audit_log.debug("_find_pid_by_port_fallback error=%s", type(exc).__name__)
        return []


def stop(engine_code: str, endpoint: str) -> StopResult:
    """按配方或端口优雅关闭这一档本机引擎。"""
    recipe = recipe_for(engine_code)
    if recipe is None:
        return StopResult(False, engine_code, False,
                          f"{engine_code} 没有内置控制配方：平台不会执行未登记的关闭命令。")

    # 如果本来就没有在答话，说明服务未在运行
    if not _already_answering(engine_code, endpoint):
        return StopResult(True, engine_code, False,
                          f"{recipe['label']} 未在运行或未监听端口，无需关闭。")

    # 优先尝试 AppleScript 优雅退出原生 App（如 Draw Things 或 ComfyUI 外壳）
    app_name = recipe.get("app_name")
    if app_name:
        try:
            subprocess.run(["osascript", "-e", f'quit app "{app_name}"'],
                           capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            _audit_log.debug("stop_fallback error=%s", type(exc).__name__)
            pass

    # 解析端口，针对服务型进程（如 ollama）或未能通过 quit 释放的进程进行精准 SIGTERM
    try:
        parsed = urllib.parse.urlparse(endpoint)
        port = parsed.port
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        _audit_log.debug("stop_fallback error=%s", type(exc).__name__)
        port = None

    keywords = recipe.get("process_keywords") or [recipe.get("process_keyword", engine_code)]
    if port:
        pids = _find_pid_by_port(port, keywords)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    # 等待端口释放（最多 6 秒）
    # 大模型服务或原生 App 退出、保存快照与释放显存需要 2~5 秒
    deadline = time.monotonic() + 6.0
    halfway_handled = False
    while time.monotonic() < deadline:
        time.sleep(POLL_EVERY)
        if not _already_answering(engine_code, endpoint):
            return StopResult(True, engine_code, True,
                              f"已成功关闭 {recipe['label']} 服务进程。")
        # 过了 3.5 秒如果还在运行，且有对应 port，补发一次退出信号
        if not halfway_handled and (deadline - time.monotonic() < 2.5):
            halfway_handled = True
            if port:
                remained_pids = _find_pid_by_port(port, keywords)
                for pid in remained_pids:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass

    if not _already_answering(engine_code, endpoint):
        return StopResult(True, engine_code, True,
                          f"已成功关闭 {recipe['label']} 服务进程。")

    return StopResult(False, engine_code, False,
                      f"已发出关闭信号，但 {recipe['label']} 端口仍在响应，可能正在处理未完作业，请稍后重试。")
