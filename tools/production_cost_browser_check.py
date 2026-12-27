"""隔离浏览器验收制作成本。默认用临时视频，--rain 可复演旧码头已有素材和回执，不连接云端。"""
import argparse
import json
import subprocess
import time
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
    if not rain:
        # 两次真实合成，各版都引用同一个导入镜头。版本号与作业号故意不同。
        import worker
        base = bc.api(url, token)
        second = bc.api(f"/api/projects/{base['project_id']}/compositions", token, "POST",
                        {"episode_id": base["episode_id"], "fps": 16})
        assert worker.run_once("cost-recut") == second["job_id"]
    total = "0.197552" if rain else "0.052667"
    count = 9 if rain else 2

    def wait(expr, name):
        started = time.monotonic()
        observed = bc.wait_for(c, expr, timeout=8)
        elapsed = round(time.monotonic() - started, 3)
        assert observed is True, (name, observed, elapsed, c.eval("""[
          location.hash,window.__errs,q('.pcost-dialog')?.innerText.slice(-500),q('.toast')?.innerText,
          document.visibilityState,document.readyState,q('#pcost-refresh')?.disabled,
          performance.getEntriesByType('resource').filter(r=>r.name.includes('/production-cost?'))
            .map(r=>[r.startTime,r.responseEnd,r.duration])]"""))
        if name == "成片中心使用原回执时价":
            print("读取原金额", total, "耗时", elapsed, "秒", flush=True)

    def click(selector):
        wait(f"visible(q('{selector}'))", selector)
        c.eval(f"q('{selector}').click()")

    def screen(width, prefix=""):
        bc.viewport(c, width, 844 if width == 390 else 1024)
        wait("""[q('.pcost-dialog .modal-box'),q('.pcost-dialog .modal-body'),...qa('.pcost-item,.pcost-metrics')]
          .every(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)
          && qa('.pcost-metrics').every(row=>[...row.querySelectorAll('strong')].every(el=>
             Math.abs(el.getBoundingClientRect().top-row.querySelector('strong').getBoundingClientRect().top)<1))
          && visible(q('#pcost-close'))""", f"{width} 像素无裁切")
        bc.capture(c, out, f"production-cost-{prefix}{'rain-' if rain else ''}{width}")

    bc.mc.go(c, bc.BASE + "/#production")
    click("#pb-production-cost")
    wait("visible(q('#pcost-open'))", "已有合成")
    check_imports(c, token, url, wait, screen)
    data = check_cost_report(c, lambda: bc.api(url, token), click, wait,
                             lambda selector, path: bc.choose_file(c, selector, path), report,
                             used=used, count=count, total=total)
    if rain:
        assert data["summary"]["times"]["execution_us"]["sum"] == 450_118_000
        assert data["summary"]["currencies"][0]["micros"]["retake"] == 93028
    assert c.eval("visible(q('#pcost-apply')) && visible(q('[data-pcost-generation]'))"), "有回执允许试算"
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
    previous = c.eval("performance.timeOrigin")
    bc.mc.go(c, bc.BASE + "/#composition")
    wait(f"""performance.timeOrigin !== {previous} && location.hash==='#composition'
            && document.readyState==='complete' && visible(q('#cp-production-cost'))""", "新文档的成片入口")
    c.eval("q('#cp-production-cost').click()")
    wait(f"q('[data-pcost-total]')?.textContent==='{total}'", "成片中心使用原回执时价")
    click("#pcost-close")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 桌面和手机、临时时价重算、成片中心读取原金额", flush=True)


def check_imports(c, token, url, wait, screen):
    read = bc.api(url, token)
    assert not read["summary"]["count"] and read["unpriced_imports"] == len(read["imports"]) > 0
    assert c.eval("""!q('[data-pcost-generation]') && !q('[data-pcost-total]') &&
        q('.pcost-empty').innerText.includes('不按生成时价计费') && q('#pcost-apply').disabled"""), "导入无生成账单"
    c.eval("""window.trialCalls=[]; const originalFetch=window.fetch;
        window.fetch=(input,init)=>{
          const url=new URL(input.url||input,location.href);
          if(url.pathname.endsWith('/production-cost') && url.searchParams.has('hourly_rate'))trialCalls.push(url.href);
          return originalFetch(input,init);
        };
        q('#pcost-rate').focus(); q('#pcost-rate').value='3.6';""")
    assert c.eval("document.activeElement===q('#pcost-rate') && q('#pcost-rate').value==='3.6'"), "时价仍可输入"
    press(c, "Enter")
    c.eval("q('#pcost-apply').click()")
    assert c.eval("!trialCalls.length && !q('.pcost-dialog .modal-body').inert"), "导入不发空试算"
    c.eval("q('#pcost-rate').value='';q('#pcost-rate').blur()")

    def seconds(us):
        return f"{us / 1_000_000:,.6f}".rstrip("0").rstrip(".") + " 秒"

    jobs = {r["job_id"]: r["execution_us"] for r in read["rows"] if r["source"] == "compose"}
    assert len(jobs) == len(read["versions"]) and all(v is not None for v in jobs.values())
    for i, version in enumerate(read["versions"] + [read["chosen"]]):
        if i:
            c.eval(f"""(()=>{{const select=q('#pcost-version'); select.value='{version['id']}';
                       select.dispatchEvent(new Event('change', {{bubbles:true}}))}})()""")
            wait(f"q('#pcost-version').value==='{version['id']}' && !q('#pcost-refresh').disabled", "切换成本版本")
        n = len(read["imports"])
        assert c.eval("qa('[data-pcost-local] strong').map(el=>el.textContent)") == [
            f"{n} / {n}", seconds(jobs[version["job_id"]]), seconds(sum(jobs.values()))
        ], "按版本核对导入与本集合成秒数"
    for width in (320, 390, 820, 1440):
        screen(width, "imports-")
    print("通过 · 纯导入不发无效试算、源片原价缺失、合成分版计时、四档视口", flush=True)


def main(screenshots=None, rain=None, frontend=None):
    with TemporaryDirectory() as temp, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        check(c, token, Path(temp), screenshots, rain)


MUTATIONS = {
    "total": ("js/production-cost-view.js", "money(micros.total)", "money(micros.used)", "确切生成总金额"),
    "empty": ("js/production-cost.js", "if (q('#pcost-apply').disabled) return;", "", "导入不发空试算"),
    "compose": ("js/production-cost-view.js", "seconds(selected?.execution_us)", "seconds(total)",
                "按版本核对导入与本集合成秒数"),
}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不允许关闭断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--rain", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        name, old, new, reason = MUTATIONS[args.mutation]
        with bc.mutated_frontend(name, old, new) as copy:
            try:
                main(frontend=copy)
            except AssertionError as error:
                if str(error) != reason:
                    raise
                print("已拦截 ·", reason)
            else:
                raise AssertionError("未拦截变异 · " + reason)
    else:
        main(args.screenshots, args.rain)
