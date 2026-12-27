"""在本机 Safari 的临时自检标签页验收桌面工作区。无需扩展、远程驱动或现役账号。"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from desktop_composition_sample import PARTS, seed_cut
from desktop_delivery_browser_check import DELIVERY, delivery_probe, seed_delivery
from desktop_models_browser_check import MODELS, model_probe, seed_models
from desktop_training_case import TRAINING, seed_training, training_probe
from desktop_workspace_browser_check import LAP, SCRIPT, TIME, bc, seed
from view_density_browser_check import MEASURE

REVIEW = ("screen", "linked", "monitor", "cues", "handback")


def prepare(tide, preparation, only_preparation, review_only=False, composition_only=False, delivery_only=False, models_only=False, training_only=False):
    mc = bc.mc
    os.environ.update(
        FASTVIDEO_TEST_SKIP_ENV="1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1" if preparation else "0",
        FASTVIDEO_ALLOW_MOCK="1",
        FASTVIDEO_ADMIN_PASSWORD=secrets.token_urlsafe(32),
    )
    mc.prepare_env(copy_live=False)
    token = mc.mint_admin_session()
    service = mc.H.start_service(mc.PORT)
    try:
        mc.wait_server()
        pid, eid, rows = seed(token, tide)
        extra, shared = None, ""
        if preparation:
            from desktop_preparation_browser_check import probe, seed_preparation

            extra = (seed_training if training_only else seed_models if models_only else seed_delivery if delivery_only else seed_cut if composition_only else seed_preparation)(token, pid, eid, rows)
            shared = "window.readPrepView=readView;\n" + probe()
            if training_only:
                shared += training_probe()
            elif models_only:
                shared += model_probe()
            elif delivery_only:
                shared += delivery_probe()
            elif composition_only:
                shared += "\nwindow.prepParts=" + json.dumps(PARTS) + ";\n"
            elif review_only:
                shared += "\nwindow.prepParts=" + json.dumps(REVIEW) + ";\n"
    finally:
        mc.H.stop(service)
    sid, jid = rows[3]
    front = mc.TMP / "safari"
    shutil.copytree(mc.BACKEND.parent / "frontend", front)
    index = front / "index.html"
    index.write_text(
        index.read_text().replace(
            "</body>", '<script src="/js/safari-qa.js"></script></body>'
        )
    )
    js = Path(__file__).with_name("desktop_safari_probe.js").read_text()
    constants = json.dumps(
        {
            "time": TIME,
            "shot": sid,
            "job": jid,
            "preparation": extra,
            "onlyPreparation": only_preparation,
        }
    )
    (front / "js/safari-qa.js").write_text(
        mc.COLLECT_ERRORS
        + "\n"
        + "\nconst savedPrefs = ['fv.sidebar','fv.theme','fv.sidebar.wide','fv.sidebar.laptop'].map(key=>[key,localStorage.getItem(key)]);\n"
        + SCRIPT
        + "\nconst qaSample="
        + constants
        + ";\nconst runLap="
        + LAP
        + ";\nconst readView=()=>"
        + MEASURE
        + ";\n"
        + shared
        + js
    )
    return token, front, pid, eid


def run(tide, preparation=False, only_preparation=False, review_only=False, composition_only=False, delivery_only=False, models_only=False, training_only=False):
    # 独立 CLI 进程中先切临时库、文件和 Worker 目录，再加载后端模块。
    token, front, preview_project, front_episode = prepare(tide, preparation or only_preparation, only_preparation, review_only, composition_only, delivery_only, models_only, training_only)
    import config
    import deps
    import uvicorn
    from fastapi import Request
    from fastapi.responses import RedirectResponse, Response

    if config.DB_PATH.resolve() != (bc.mc.TMP / "platform.db").resolve():
        raise RuntimeError("Safari 检查只允许临时空库")
    config.FRONTEND_DIR = front
    # Cookie 按主机共享，端口不会隔离，避免覆盖用户在 8000 端口的登录。
    cookie = deps.COOKIE_NAME = "fv_test_" + secrets.token_hex(8)
    from main import app

    port = bc.mc.H.free_port()
    origin = f"http://127.0.0.1:{port}"
    start = "/start-" + secrets.token_urlsafe(26)
    # 自检标签页暂时转到后台时 Safari 可挂起绘制。仅 D2 给切换窗口留出时间。
    timeout = 480 if preparation or only_preparation else 170
    done = threading.Event()
    report = {}

    @app.middleware("http")
    async def receive(request: Request, call_next):
        nonlocal start
        if request.headers.get("host") != f"127.0.0.1:{port}":
            return Response(status_code=403)
        if start and request.url.path == start and request.method == "GET":
            start = None
            print("Safari 已连接到隔离项目", flush=True)
            response = RedirectResponse(
                "/" if only_preparation else "/#writing/2",
                status_code=303,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
            response.set_cookie(
                cookie, token, httponly=True, max_age=timeout + 10, samesite="lax"
            )
            return response
        if (
            request.url.path in {"/finished", "/checkpoint"}
            and request.method == "POST"
        ):
            if (
                request.headers.get("origin") != origin
                or request.cookies.get(cookie) != token
            ):
                return Response(status_code=403)
            if request.url.path == "/checkpoint":
                progress = await request.json()
                print("Safari", str(progress.get("step", ""))[:100], flush=True)
                return Response(status_code=204)
            report.update(await request.json())
            response = Response(status_code=204)
            response.delete_cookie(cookie)
            done.set()
            return response
        # 只放行隔离样例项目的只读预演。创建、重试及所有其他写操作仍返回 405。
        if (request.method == "POST" and (preparation or only_preparation)
                and request.url.path in {f"/api/projects/{preview_project}/pipeline/preview",
                    f"/api/workbench/{preview_project}/training/diagnose",
                    f"/api/workbench/{preview_project}/training/repair-evidence",
                    f"/api/projects/{preview_project}/composition-plan",
                    f"/api/projects/{preview_project}/episodes/{front_episode}/audio/audition"}
                and request.headers.get("origin") == origin and request.cookies.get(cookie) == token):
            return await call_next(request)
        if request.method not in {"GET", "HEAD"}:
            return Response(status_code=405)
        return await call_next(request)

    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="error", access_log=False
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(120):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started, "Safari 测试服务未启动"
        if os.getenv("FASTVIDEO_SAFARI_WINDOW") == "1":
            # 独立窗口便于保留用户原先的标签，在前台切应用时不主动抢回焦点。
            show = 'tell application "Safari" to activate\n' if os.getenv("FASTVIDEO_SAFARI_FOCUS") == "1" else ""
            script = ('on run args\nset dest to item 1 of args\n'
                      'tell application "Safari" to make new document with properties {URL:dest}\n'
                      + show + 'end run')
            subprocess.run(["osascript", "-e", script, origin + start], stdout=subprocess.DEVNULL, check=True, timeout=35)
        else:
            subprocess.run(["open", "-a", "Safari", origin + start], check=True)
        print("Safari 自检页已打开。请保留此测试标签页到自检结束。", flush=True)
        if not done.wait(timeout):
            raise TimeoutError(f"等待 Safari 回执超过 {timeout} 秒，请核对最后一条进度与标签页可见性")
        return report
    finally:
        server.should_exit = True
        thread.join(timeout=6)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tide", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--preparation", action="store_true", help="追加 D2 创作准备的双主题回归"
    )
    parser.add_argument(
        "--preparation-only",
        action="store_true",
        help="单独验收 D2，不先跑旧版性能计时",
    )
    parser.add_argument("--training-only", action="store_true")
    parser.add_argument("--models-only", action="store_true")
    parser.add_argument("--delivery-only", action="store_true")
    parser.add_argument("--composition-only", action="store_true")
    parser.add_argument("--review-only", action="store_true", help="只跑审核中心双主题联动")
    args = parser.parse_args()
    if sum((args.training_only, args.models_only, args.delivery_only, args.composition_only, args.review_only)) > 1:
        parser.error("请选择一项单模块检查")
    if args.training_only or args.models_only or args.review_only or args.composition_only or args.delivery_only:
        args.preparation_only = True
    if sys.platform != "darwin":
        parser.error("此检查需要装有 Safari 的 Mac")
    result = run(args.tide, args.preparation, args.preparation_only, args.review_only, args.composition_only, args.delivery_only, args.models_only, args.training_only)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    verify_report(result, args.preparation, args.preparation_only, args.review_only, args.composition_only, args.delivery_only, args.models_only, args.training_only)


def verify_report(result, preparation=False, only_preparation=False, review_only=False, composition_only=False, delivery_only=False, models_only=False, training_only=False):
    """复验自检标签返回的完整记录。缺项、错误和重复场景都不可通过。"""
    print(result["platform"], result["steps"])
    assert not result.get("error") and not result.get("errors"), (
        result.get("error"),
        result.get("details"),
        result.get("errors"),
    )
    if not only_preparation:
        assert len(result["rows"]) == 2 and all(
            len(r["attempts"]) == 5 for r in result["rows"]
        )
        print("PASS Safari 双主题桌面往返")
    if preparation or only_preparation:
        assert len(result["preparation"]) == (2 * len(TRAINING) if training_only else 2 * len(MODELS) if models_only else 2 * len(DELIVERY) if delivery_only else 2 * len(PARTS) if composition_only else 2 * len(REVIEW) if review_only else 76)
        for row in result["preparation"]:
            assert row["spill"] == 0 and row["small"] == 0, row
            if row["name"] in ("linked", "monitor"):
                assert row["offsetMs"] < 42, row
            if row["name"] == "handback":
                assert abs(row["at"] - 8.678) < .075, row
            if row["name"] == "mix":
                assert 1 < row["mixSeconds"] <= 12.01, row
            if row["name"] == "voices":
                assert row["secondDuration"] > 2.5, row
        for mode in ("day", "night"):
            names = [r["name"] for r in result["preparation"] if r["mode"] == mode]
            if training_only:
                assert tuple(names) == TRAINING, (mode,names)
                continue
            elif models_only:
                assert tuple(names) == MODELS, (mode,names)
                continue
            if delivery_only:
                assert tuple(names) == DELIVERY, (mode, names)
                continue
            if composition_only:
                assert tuple(names) == PARTS, (mode, names)
                continue
            if review_only:
                assert tuple(names) == REVIEW, (mode, names)
                continue
            assert len(names) == len(set(names)) == 38 and {
                "screen", "linked", "monitor", "cues", "handback",
                "voices", "mix", "score", "effects", "sync",
                "queue", "compare", "compose", "gallery", "pipeline", "branches", "budget",
                "review", "manuscript", "references", "storyboard", "world", "relations", "timeline", "storyIssue"
            } <= set(names), (mode, names)
        print("PASS Safari", "LoRA 训练中心" if training_only else "模型中心" if models_only else "交付中心" if delivery_only else "成片中心" if composition_only else "审核中心" if review_only else "创作准备", len(result["preparation"]))


if __name__ == "__main__":
    main()
