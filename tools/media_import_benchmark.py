"""从真实浏览器选视频并核对每笔入库。手动运行，依赖本机样本清单，不访问现役服务。"""

import argparse
import contextvars
import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path
from time import perf_counter as clock
from unittest.mock import patch


def serve():
    """只在子进程建立计时边界。所有读、写、探测、解码和回执都调用原实现。"""
    import config
    import uvicorn

    assert (
        Path(os.environ["FASTVIDEO_DB"]).resolve()
        == Path(sys.argv[3]).resolve() / "platform.db"
    )
    assert config.DB_PATH.resolve() == Path(os.environ["FASTVIDEO_DB"]).resolve()
    config.FRONTEND_DIR = Path(sys.argv[1])
    from main import app
    from routers import jobs as api_jobs
    from services.jobs_pkg import media_import as imp

    assert Path(imp.__file__).resolve().is_relative_to(Path.cwd())
    profile = contextvars.ContextVar("profile", default=None)

    @contextmanager
    def interval(name):
        start = clock()
        try:
            yield
        finally:
            row = profile.get()
            if row is not None:
                row[name] = round((clock() - start) * 1000, 3)
                row[name + "_calls"] = row.get(name + "_calls", 0) + 1

    def meter(fn, label):
        def timed(*args, **kwargs):
            with interval(label):
                return fn(*args, **kwargs)

        return timed

    class Calls:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def run(self, args, *, check, **kwargs):
            row = profile.get()
            if "-abort_on" in args and row is not None:
                row["threads"] = int(args[args.index("-threads") + 1])
                row["pipe"] = kwargs["stdout"] == subprocess.PIPE
                with interval("decode"):
                    return subprocess.run(args, check=check, **kwargs)
            return subprocess.run(args, check=check, **kwargs)

    imp.subprocess = Calls()
    imp.validators.inspect = meter(imp.validators.inspect, "probe")
    imp.save_upload = meter(imp.save_upload, "copy_hash")
    imp._verify_batch_original = meter(imp._verify_batch_original, "verify_reused")
    register = imp.register_local_result

    @contextmanager
    def publication(*args, **kwargs):
        with interval("publish"), register(*args, **kwargs) as job:
            yield job

    imp.register_local_result = publication
    endpoint = api_jobs.import_shot_media

    def record(*args, **kwargs):
        row = profile.get()
        if row is not None:
            row["before_service"] = round((clock() - row["start"]) * 1000, 3)
        with interval("service"):
            return endpoint(*args, **kwargs)

    api_jobs.import_shot_media = record

    async def measured(scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith("/media"):
            return await app(scope, receive, send)
        row = {"start": clock()}
        key = profile.set(row)

        async def sent(event):
            if event["type"] == "http.response.start":
                row["server"] = round((clock() - row.pop("start")) * 1000, 3)
                event["headers"] = [
                    *event["headers"],
                    (b"x-test-phases", json.dumps(row).encode("ascii")),
                ]
            await send(event)

        try:
            await app(scope, receive, sent)
        finally:
            profile.reset(key)

    uvicorn.run(measured, host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")


def recorder():
    return r"""
window.stats={requests:[],urls:0,revoked:0};
const send=window.fetch;
window.fetch=async(input, opts={})=>{
 const path=new URL(input.url||input,location.href).pathname;
 if(!path.endsWith('/media')||opts.method!=='POST')return send(input,opts);
 const t=performance.now();
 const response=await send(input,opts);
 const got=performance.now();
 const data=await response.clone().json();
 stats.requests.push({path,status:response.status, job:data.job_id,reused:data.reused,
      ms:got-t, server:JSON.parse(response.headers.get('x-test-phases')),name:opts.body.get('file').name});
 return response;
};
for(const [method,key] of [['createObjectURL','urls'],['revokeObjectURL','revoked']]){
 const orig=URL[method].bind(URL);URL[method]=(...args)=>{stats[key]++;return orig(...args)};
}
window.begin=(n)=>{
 window.stats={n,requests:[],urls:0,revoked:0,pick_ms:0,removed:0};
 const body=q('#bm-body');
 const ob=new MutationObserver(()=>{
    if(body.inert)return;
    const all=q('[data-bm-tab=all]'),done=q('[data-bm-tab=done]');
    if(!all)return;
    if(all.textContent==='全部 '+n && !stats.previewEnd) stats.previewEnd=performance.now();
    if(done?.textContent==='已完成 '+n){
      stats.end=performance.now();
      ob.disconnect()
    }
 });
 ob.observe(body,{childList:true,attributes:true,attributeFilter:['inert']});
 window.previewStart=performance.now();
};
window.checkRow=seq=>{
 const box=q('[data-bm-row][data-seq="'+seq+'"] [data-bm-pick]');
 if(!box||box.disabled||box.checked||!box.closest('article').innerText.includes('已有视频作业'))
   throw Error('缺少已有版本提示 '+seq);
 const imgs=qa('#bm-body .bm-thumb img');
 const t=performance.now();box.click();
 if(!q('[data-bm-row][data-seq="'+seq+'"] [data-bm-pick]:checked'))throw Error('没有勾选');
 stats.pick_ms+=performance.now()-t;
 stats.removed+=imgs.filter(i=>!i.isConnected).length;
};
window.onFile=()=>{window.previewStart=performance.now()};
document.addEventListener('change',e=>{
 if(['bm-dir','bm-files'].includes(e.target.id))onFile()
},true);
window.commit=()=>{
 stats.preview_ms=stats.previewEnd-previewStart;
 stats.start=performance.now();
 q('#bm-submit').click();
};
"""


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def bench(opts):
    import production_browser_check as bc

    samples = opts.samples.resolve(strict=True)
    index = json.loads((samples / "样本.json").read_text())
    dst = opts.output
    dst.mkdir(parents=True, exist_ok=False)
    app = opts.app.resolve(strict=True)
    backend = app / "backend"
    frontend = app / "frontend"

    def server(port, **kwargs):
        cmd = [
            sys.executable,
            "-B",
            "-c",
            "import runpy;runpy.run_path("
            + repr(str(Path(__file__).resolve()))
            + ")['serve']()",
            str(frontend),
            str(port),
            str(bc.mc.TMP),
        ]
        return subprocess.Popen(cmd, cwd=backend)

    with (
        patch.object(bc.mc.H, "start_service", server),
        bc.isolated_browser(bc.FORM_RECORDER + recorder(), frontend=frontend) as (
            c,
            token,
        ),
        closing(c.s),
    ):
        import jobfiles
        from db import transaction
        from repositories.content import episodes, shots
        from repositories.jobs import jobs

        pid = bc.api("/api/projects", token, "POST", {"name": "批量导入分段观测"})["id"]
        bc.viewport(c, 1440, 960)
        js = c.eval
        run_id = 0
        records = []

        def wait(cond, budget=25):
            assert bc.wait_for(c, cond, budget), (
                cond,
                js(
                    "[location.hash,window.__errs,q('#bm-message')?.innerText,document.body.innerText.slice(-380)]"
                ),
            )

        def episode(label, n, template):
            with transaction():
                eid = episodes.create(pid, label)["id"]
                ids = {}
                for seq in range(1, n + 1):
                    duration = round(
                        float(
                            index[template][str(seq) if template == "初剪" else "1"][
                                "duration"
                            ]
                        )
                    )
                    ids[seq] = shots.create(eid, f"镜 {seq}", "核对原片", duration, [])[
                        "id"
                    ]
            return eid, ids

        def load(eid, ids):
            nonlocal run_id
            run_id += 1
            bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
            c.cmd("Page.navigate", url=bc.BASE + f"/?measurement={run_id}#writing/2")
            wait(
                f"location.search==='?measurement={run_id}' && window.q && visible(q('#shot-batch-media'))"
            )
            js("q('#shot-batch-media').click()")
            wait(
                f"visible(q('#bm-folder')) && q('#bm-title').parentElement.textContent.includes('全集 {len(ids)} 镜')"
            )

        def upload(ctx, template, n, mode="首批", previous=None):
            eid, ids = ctx
            seqs = sorted(int(i) for i in index[template])[:n]
            assert len(seqs) == n
            files = [samples / template / f"Shot{i:03}.mp4" for i in seqs]
            manifest = [index[template][str(i)] for i in seqs]
            assert all(
                f.stat().st_size == item["size"]
                for f, item in zip(files, manifest, strict=True)
            )
            load(eid, ids)
            loadavg = os.getloadavg()
            js(f"begin({n});void 0")
            if template in ("修订", "初剪"):
                bc.choose_files(c, "#bm-dir", [samples / template])
            else:
                bc.choose_files(c, "#bm-files", files)
            wait("!!stats.previewEnd", 100)
            assert js(
                "!stats.requests.length && !__errs.length && stats.urls===stats.n && stats.revoked===stats.n"
            ), js("[stats,__errs]")
            if previous:
                assert js("q('#bm-submit').disabled && !q('[data-bm-pick]:checked')")
                for offset, seq in enumerate(seqs):
                    if offset and not offset % 12:
                        js("""q('[data-bm-page="1"]').click()""")
                    js(f"checkRow({seq})")
            assert js(
                "visible(q('#bm-submit')) && q('#bm-submit').textContent==='确认导入 '+stats.n+' 镜'"
            ), js("q('#bm-message').innerText")
            if opts.pictures and mode == "返工":
                bc.capture(c, dst, mode + "勾选")
            js("commit()")
            wait(
                "!!stats.end || (!q('#bm-body').inert && stats.requests.length>0)",
                max(180, n * 12),
            )
            wait(f"stats.requests.length==={n} && !!stats.end", 5)
            data = js("stats")
            assert not js("__errs.length") and not c.dialogs
            assert data["previewEnd"] and data["preview_ms"] > 0
            data.update(
                label=template + "-" + str(n) + "-" + mode,
                mode=mode,
                load=loadavg,
                upload_ms=data["end"] - data["start"],
            )
            data["total_ms"] = data["preview_ms"] + data["upload_ms"]
            data["bytes"] = sum(r["size"] for r in manifest)
            data["digest"] = hashlib.sha256(
                "".join(x["hash"] for x in manifest).encode()
            ).hexdigest()
            data["ids"] = []
            for seq, req, meta, f in zip(
                seqs, data["requests"], manifest, files, strict=True
            ):
                assert (
                    req["path"] == f"/api/shots/{ids[seq]}/media"
                    and req["name"] == f.name
                    and req["status"] == 201
                ), req
                assert req["reused"] == (mode == "复用") and bool(req["job"])
                if previous:
                    assert (req["job"] == previous[seq]) == (mode == "复用")
                s = req["server"]
                for k in ("probe", "decode", "copy_hash", "publish", "service"):
                    assert s[k] > 0 and s[k + "_calls"] == 1, s
                assert (s.get("verify_reused_calls", 0) == 1) == (mode == "复用")
                job = jobs.get(req["job"])
                assert (
                    job["status"] == "succeeded"
                    and job["shot_id"] == ids[seq]
                    and job["episode_id"] == eid
                )
                params = json.loads(job["params_json"])
                output = jobfiles.artifact_at(job["result_paths_json"], 0)
                assert params["filename"] == f.name and params["sha256"] == meta[
                    "hash"
                ] == sha(output)
                assert params["bytes"] == meta["size"] == output.stat().st_size
                if template not in ("初剪", "修订"):
                    assert (params["width"], params["height"]) == (
                        meta["width"],
                        meta["height"],
                    )
                data["ids"].append(req["job"])
            assert len(set(data["ids"])) == n
            if opts.pictures and mode == "返工":
                bc.capture(c, dst, mode + "回执")
            records.append(data)
            (dst / "samples.json").write_text(json.dumps(records, ensure_ascii=False))
            print(
                time.strftime("%T"),
                data["label"],
                *[
                    round(data[k], 1)
                    for k in ("preview_ms", "pick_ms", "upload_ms", "total_ms")
                ],
                data["removed"],
                round(loadavg[0], 1),
                flush=True,
            )
            return dict(zip(seqs, data["ids"], strict=True))

        def rework():
            ctx = episode("有初剪的百镜", 100, "初剪")
            first = upload(ctx, "初剪", 100)
            for i in index["修订"]:
                item = first[int(i)]
                base = f"/api/jobs/{item}"
                initial = bc.api(base + "/review-checklist", token)
                assert len(initial["human"]) == 5
                checks = bc.api(
                    base + "/review-checklist",
                    token,
                    "POST",
                    {
                        "base_version": initial["version"],
                        "items": [
                            {
                                "code": x["code"],
                                "state": "issue"
                                if x["code"] == "content.no_defect"
                                else "pass",
                            }
                            for x in initial["human"]
                        ],
                    },
                )
                assert checks["can_approve"] and not checks["missing"]
                receipt = bc.api(
                    base + "/review-sign",
                    token,
                    "POST",
                    {
                        "anchor": "artifact",
                        "base_version": initial["version"],
                        "decision": "returned",
                        "note": "测试退回",
                    },
                )
                assert receipt["signatures"][0]["decision"] == "returned"
            new = upload(ctx, "修订", 20, "返工", first)
            for i, jid in new.items():
                assert not bc.api(f"/api/jobs/{jid}/review", token)["signatures"]
                assert (
                    bc.api(f"/api/jobs/{first[i]}/review", token)["signatures"][0][
                        "decision"
                    ]
                    == "returned"
                )
            assert len(jobs.ids_for_project(pid)) == sum(
                x["n"] for x in records if x["mode"] != "复用"
            )

        def empty():
            upload(episode("百镜空白对照", 100, "初剪"), "修订", 20, "空镜")

        if opts.suite == "pilot":
            cases = [("720p-8", 1), ("1080p-128", 4), ("高码流", 1)]
        elif opts.suite == "matrix":
            cases = [(str(h) + "p-8", n) for h in (720, 1080, 2160) for n in (1, 4, 12)]
            cases += [("1080p-" + str(size), 4) for size in (1, 32, 128)]
            cases += [("1080p-8", n) for n in (20, 50, 100)] + [("高码流", 4)]
        else:
            cases = []
        if opts.reverse:
            cases.reverse()
        for label, count in cases:
            ctx = episode(label + " " + str(count), count, label)
            actual = upload(ctx, label, count)
            if label == "1080p-128":
                upload(ctx, label, count, "复用", actual)
        if opts.suite in ("matrix", "rework"):
            for proc in [empty, rework] if opts.reverse else [rework, empty]:
                proc()
        assert sum(len(x["ids"]) for x in records if x["mode"] != "复用") == len(
            jobs.ids_for_project(pid)
        )
        assert not list((bc.mc.TMP / "jobs").glob(".shot-media-*"))
        print(
            "PASS",
            len(records),
            len(jobs.ids_for_project(pid)),
            c.cmd("Browser.getVersion")["product"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("app"))
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pictures", action="store_true")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument(
        "--suite", choices=["pilot", "matrix", "rework"], default="pilot"
    )
    if not __debug__:
        parser.error("必须开启断言")
    bench(parser.parse_args())
