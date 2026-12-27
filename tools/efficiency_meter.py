"""隔离浏览器的用户意图与等待计量。不上报任何遥测，不记录输入内容。"""

import json
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import production_browser_check as bc


class Meter:
    def __init__(self, c, token, output, watch, pictures):
        self.c = c
        self.token = token
        self.output = output
        self.watch = watch
        self.pictures = pictures
        self.rows = []
        self.events = []
        self.route = self.page = None
        self.start = time.perf_counter()

    def stage(self, name):
        if self.rows:
            self.track()
        self.row = {
            "stage": name,
            "actions": 0,
            "decisions": 0,
            "pages": 0,
            "modules": 0,
            "wait_ms": 0,
            "playback_ms": 0,
        }
        self.rows.append(self.row)
        print(name, flush=True)

    def record(self, kind, label, *, decision="", elapsed=0, **extra):
        if kind in {"click", "input", "file", "play"}:
            self.row["actions"] += 1
            self.row["decisions"] += int(bool(decision))
        if kind in {"wait", "worker", "download"}:
            self.row["wait_ms"] += elapsed
        elif kind == "play":
            self.row["playback_ms"] += elapsed
        self.events.append(
            dict(
                stage=self.row["stage"],
                kind=kind,
                label=label,
                decision=decision,
                at_ms=round(1000 * (time.perf_counter() - self.start), 3),
                elapsed_ms=elapsed,
                **extra,
            )
        )

    @contextmanager
    def timed(self, kind, label, **kw):
        start = time.perf_counter()
        yield
        self.record(
            kind, label, elapsed=round(1000 * (time.perf_counter() - start), 3), **kw
        )

    def track(self):
        route = self.c.eval("location.hash")
        if route == self.route:
            return
        module = route.split("/")[0]
        page = (
            "/".join(route.split("/")[:2])
            if module in {"#writing", "#audio"}
            else module
        )
        if self.page and self.page != page:
            self.row["pages"] += 1
            self.row["modules"] += int(module != self.page.split("/")[0])
        self.record("route", route, page=page)
        self.route, self.page = route, page

    def api(self, path):
        with self.timed("probe", path):
            return bc.api(path, self.token)

    def wait(self, expr, label, timeout=12):
        end = time.perf_counter() + timeout
        with self.timed("wait", label):
            while not self.c.eval(expr):
                if time.perf_counter() >= end:
                    raise AssertionError(
                        (
                            label,
                            self.c.eval(
                                "[location.hash,window.__errs,document.body.innerText.slice(-560)]"
                            ),
                        )
                    )
                time.sleep(0.01)
        self.track()

    def click(self, selector, decision="", *, pointer=False):
        el = "q(" + json.dumps(selector) + ")"
        self.wait(f"visible({el}) && !{el}.closest('[inert]')", selector)
        with self.timed("click", selector, decision=decision):
            if pointer:
                pos = self.c.eval(f"""(()=>{{const e={el};e.scrollIntoView({{block:'center',behavior:'instant'}});
                    const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
                    return e.contains(document.elementFromPoint(x,y))?[x,y]:null}})()""")
                assert pos, ("下载入口被遮挡", selector)
                for kind in ("mousePressed", "mouseReleased"):
                    self.c.cmd(
                        "Input.dispatchMouseEvent",
                        type=kind,
                        x=pos[0],
                        y=pos[1],
                        button="left",
                        clickCount=1,
                    )
            else:
                self.c.eval(f"{el}.click()")

    def fill(self, selector, value, event="input", decision=""):
        el = "q(" + json.dumps(selector) + ")"
        self.wait(f"visible({el}) && !{el}.closest('[inert]')", selector)
        with self.timed("input", selector, decision=decision):
            self.c.eval(
                f"{el}.value={json.dumps(value)};{el}.dispatchEvent(new Event('{event}',{{bubbles:true}}))"
            )

    def choose(self, selector, file, decision):
        self.wait(f"!!q('{selector}') && !q('{selector}').disabled", selector)
        with self.timed("file", selector, decision=decision):
            bc.choose_files(self.c, selector, [file])

    def worker(self, jid):
        import worker

        with self.timed("worker", str(jid)):
            assert worker.run_once("efficiency-check") == jid

    def screen(self, name):
        if self.pictures:
            with self.timed("capture", name):
                bc.capture(self.c, self.output, name, delay=0)

    def download(self, selector, filename, decision=""):
        with tempfile.TemporaryDirectory() as tmp:
            self.c.cmd(
                "Browser.setDownloadBehavior", behavior="allow", downloadPath=tmp
            )
            self.click(selector, decision, pointer=True)
            dest = self.output / filename
            with self.timed("download", filename):
                end = time.perf_counter() + 25
                while not (matches := list(Path(tmp).glob("*" + dest.suffix))):
                    assert time.perf_counter() < end, ("下载未完成", filename)
                    time.sleep(0.01)
            (source,) = matches
            dest.write_bytes(source.read_bytes())
            return dest

    def play(self, selector):
        if not self.watch:
            return
        js = self.c.eval
        with self.timed("play", selector):
            duration = js(f"""(async()=>{{const v=q('{selector}'); v.muted=true; v.currentTime=0;
                v.loop=false; await v.play(); window.measuredVideo=v; return v.duration}})()""")
            end = time.perf_counter() + duration + 10
            while not js(
                "measuredVideo.isConnected && measuredVideo.ended && measuredVideo.playbackRate===1"
            ):
                assert time.perf_counter() < end, (selector, duration)
                time.sleep(0.025)
            assert abs(js("measuredVideo.currentTime") - duration) < 0.05

    def save(self, success):
        for row in self.rows:
            for k in ("wait_ms", "playback_ms"):
                row[k] = round(row[k], 3)
        obj = {
            "success": success,
            "watch": self.watch,
            "pictures": self.pictures,
            "stages": self.rows,
            "elapsed_ms": round((time.perf_counter() - self.start) * 1000, 3),
            "events": self.events,
        }
        (self.output / "meter.json").write_text(
            json.dumps(obj, ensure_ascii=False, indent=2)
        )
