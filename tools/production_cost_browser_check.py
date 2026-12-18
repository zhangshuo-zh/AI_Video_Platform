"""隔离浏览器验收制作成本。默认用临时视频，--rain 可复演旧码头已有素材和回执，不连接云端。"""
import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc
from journey_delivery import RAIN_USED, check_cost_report
from nav_keyboard_browser_check import press


def seed(token, folder, rain):
    import worker
    from config import FFMPEG_BIN
    from fastapi import UploadFile
    from repositories.jobs import jobs
    from repositories.users import users
    from services.jobs_pkg.media_import import import_shot_media
    from tests.test_composition import _approve

    def api(path, **payload):
        return bc.api(path, token, "POST", payload)

    uid = bc.mc._admin_id()
    pid = api("/api/projects", name="雨夜旧码头" if rain else "制作成本验收")["id"]
    eid = api(f"/api/projects/{pid}/episodes", title="成本核对")["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    if rain:
        report = rain / "cost.json"
        shots = json.loads((rain / "audit.json").read_text())["shots"]
        used = RAIN_USED
    else:
        report = folder / "cost.json"
        times = {"submitted": "2026-12-16T10:00:00+08:00", "execution_success": "2026-12-16T10:01:01+08:00",
                     "finished": "2026-12-16T10:01:03+08:00", "execution": {"seconds": 60}}
        report.write_text(json.dumps({"currency": "CNY", "hourly_rate": 1.58, "shots": {"01": {"takes": ["01a", "01b"]}},
                                          "takes": {k: dict(times, prompt_id=k) for k in ["01a", "01b"]}}))
        shots = [{"shot": 1}]
        used = {"01b"}
    for shot in shots:
        seq = shot["shot"]
        path = folder / f"{seq:02d}.mp4"
        if not rain:
            args = ["-f", "lavfi", "-i", "color=c=blue:s=320x180:d=2:r=16"]
        elif shot["replaced"]:
            path = rain / "selects" / path.name
            args = []
        else:
            args = ["-ss", str(shot["start_seconds"]), "-i", str(rain / "repaired.mp4"),
                    "-frames:v", str(shot["frames"]), "-an"]
        if args:
            subprocess.run([FFMPEG_BIN, "-v", "error", *args, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            str(path)], check=True)
        sid = api(f"/api/episodes/{eid}/shots", summary=f"镜头 {seq}", duration=2)["id"]
        with path.open("rb") as source:
            file = UploadFile(file=source, filename=path.name, size=path.stat().st_size)
            media = import_shot_media(sid, file, 1, None, users.get_by_id(uid))
        _approve(jobs.get(media["job_id"]), pid, uid)
    composition = api(f"/api/projects/{pid}/compositions", episode_id=eid, fps=16)
    assert worker.run_once("production-cost") == composition["job_id"]
    result = bc.api(f"/api/compositions/{composition['id']}", token)
    assert result["status"] == "succeeded", result.get("error_message")
    return report, used, f"/api/episodes/{eid}/production-cost"


def check(c, token, folder, out, rain):
    report, used, url = seed(token, folder, rain)
    total = "0.197552" if rain else "0.052667"
    count = 9 if rain else 2

    def wait(expr, name):
        assert bc.wait_for(c, expr, timeout=8) is True, (name, c.eval("""[
          location.hash,window.__errs,q('.pcost-dialog')?.innerText.slice(-500),q('.toast')?.innerText]"""))

    def click(selector):
        wait(f"visible(q('{selector}'))", selector)
        c.eval(f"q('{selector}').click()")

    def screen(width):
        bc.viewport(c, width, 844 if width == 390 else 1024)
        wait("""[q('.pcost-dialog .modal-box'),q('.pcost-dialog .modal-body'),...qa('.pcost-item')]
          .every(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)
          && visible(q('#pcost-close'))""", f"{width} 像素无裁切")
        bc.capture(c, out, f"production-cost-{'rain-' if rain else ''}{width}")

    bc.mc.go(c, bc.BASE + "/#production")
    click("#pb-production-cost")
    wait("visible(q('#pcost-open'))", "已有合成")
    data = check_cost_report(c, lambda: bc.api(url, token), click, wait,
                             lambda selector, path: bc.choose_file(c, selector, path), report,
                             used=used, count=count, total=total)
    if rain:
        assert data["summary"]["times"]["execution_us"]["sum"] == 450_118_000
        assert data["summary"]["currencies"][0]["micros"]["retake"] == 93028
    print("通过 · 隔离库视频合成、逐镜登记和复用、关联和未采用", data["duration_ms"], data["summary"], flush=True)
    screen(1440)
    screen(390)
    c.eval("q('#pcost-rate').value='3.6'")
    click("#pcost-apply")
    trial = "0.450118" if rain else "0.12"
    wait(f"q('[data-pcost-total]').textContent==='{trial}'", "时价重算")
    press(c, "Escape")
    wait("!q('.pcost-dialog')", "关闭")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    bc.viewport(c, 1440, 960)
    bc.mc.go(c, bc.BASE + "/#composition")
    click("#cp-production-cost")
    wait(f"q('[data-pcost-total]')?.textContent==='{total}'", "成片中心使用原回执时价")
    click("#pcost-close")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 桌面和手机、临时时价重算、成片中心读取原金额", flush=True)


def main(screenshots=None, rain=None, frontend=None):
    with TemporaryDirectory() as temp, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        check(c, token, Path(temp), screenshots, rain)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--rain", type=Path)
    parser.add_argument("--mutation", choices=["total"])
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/production-cost-view.js", "money(micros.total)", "money(micros.used)") as copy:
            try:
                main(frontend=copy)
            except AssertionError as error:
                if str(error) != "确切生成总金额":
                    raise
                print("已拦截 · 总成本错误排除未采用和待核记录")
            else:
                raise AssertionError("未拦截总金额变异")
    else:
        main(args.screenshots, args.rain)
