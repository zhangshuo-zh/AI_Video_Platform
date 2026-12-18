#!/usr/bin/env python3
"""Empty database: restore coast, synthesize rain, change versions, sign a real FFmpeg mix."""
import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import urllib.request
import wave
import zipfile
from array import array

import production_browser_check as bc


def seed(token):
    # Delayed imports keep the whole process inside the isolated data directory.
    from fastapi import UploadFile
    from composition import foley_store as fs
    sys.path.append(str(bc.mc.BACKEND / "tests"))
    from test_m3_features import _make_approved_video

    pid = bc.api("/api/projects", token, "POST", {"name": "验收·拟音预设"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "室内雨夜"})["id"]
    sid = bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                 {"summary": "窗边", "prompt": "", "duration": 6.5, "trim_out_ms": 6000, "asset_ids": []})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    _make_approved_video(pid, eid, sid, bc.mc._admin_id(), "blue", seconds=6.5)
    legacy = {"duration": 1, "tracks": {key: {"level_db": -25} for key in fs.SOURCES},
              "cues": [], "ring_tail": [.4, .5], "ambience_dip": [0, .4, 1, .3, .5]}
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", ""))
        stream.writeframes(b"\x01\x00" * 96000)
    raw = data.getvalue()
    uploads = {f"{prefix}-{key}": UploadFile(io.BytesIO(raw), size=len(raw))
               for prefix, keys in (("source", fs.SOURCES), ("mix", fs.TRACKS)) for key in keys}
    coast = fs.save(pid, json.dumps(legacy), uploads)["revision"]
    return pid, coast


def verify_bundle(token, pid, comp, snapshot, base):
    import services
    from repositories.jobs import jobs
    from repositories.reviews import reviews

    jid = comp["job_id"]
    reviews.upsert_sign(project_id=pid, target_kind=reviews.JOB, target_id=jid, gate_id=None,
                        base_version=services.artifact_version(jobs.get(jid)), anchor="artifact",
                        decision="approved", note="隔离验收", user_id=bc.mc._admin_id())
    url = f"{base}/api/compositions/{comp['id']}/export-bundle.zip"
    req = urllib.request.Request(url, headers={"Cookie": "fv_session=" + token})
    with urllib.request.urlopen(req, timeout=30) as response:
        bundle = response.read()
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        assert json.loads(archive.read("foley/workflow.json")) == snapshot["recipe"]
        for key, digest in snapshot["source_sha256"].items():
            assert hashlib.sha256(archive.read(f"foley/{key}.wav")).hexdigest() == digest
        tracks = json.loads(archive.read("foley/composition-mix.json"))["tracks"]
        assert [item["speaker"] for item in tracks] == ["窗边雨声", "脚步与杯盏", "远雷"]
        assert archive.read("S01E01.mp4")[4:8] == b"ftyp"


def check(frontend=None):
    os.environ["FASTVIDEO_FFMPEG"] = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    os.environ["FASTVIDEO_PILOT_FOLEY_V2"] = "1"
    with bc.isolated_browser("window.q = s => document.querySelector(s)", frontend=frontend) as (c, token):
        from composition import foley_store as fs
        import worker
        pid, coast = seed(token)
        bc.mc.go(c, bc.BASE + "/#composition")

        def wait(expr):
            assert bc.wait_for(c, expr, timeout=12) is True, (
                expr, c.eval("q('[data-foley-status]')?.textContent"), c.eval("q('#cp-modal-err')?.textContent"))

        def select(revision, groups):
            c.eval(f"""(() => {{
                const h=q('[data-foley-history]'); h.value='{revision}';
                h.dispatchEvent(new Event('change'));
            }})()""")
            wait(f"document.querySelectorAll('[data-foley-tracks] button').length === {groups}")
            assert c.eval("q('[data-cp-foley-label]').textContent").endswith(revision[:8])

        wait("q('[data-foley-status]')?.textContent === '已恢复项目拟音配置'")
        c.eval("q('[data-foley]').open=true")
        assert c.eval("document.querySelectorAll('[data-foley-tracks] button').length") == 4
        assert c.eval("!q('[data-foley-rain]').hidden")
        c.eval("q('[data-foley-rain]').click()")
        wait("document.querySelectorAll('[data-foley-tracks] button').length === 3")
        assert c.eval("q('#cp-foley').disabled")
        c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=850, mobile=True, deviceScaleFactor=1)
        assert c.eval("q('[data-foley]').scrollWidth <= q('[data-foley]').clientWidth + 1"), "手机布局溢出"
        c.cmd("Emulation.clearDeviceMetricsOverride")
        c.eval("q('[data-foley-listen]').click()")
        wait("q('[data-foley-audio]').readyState >= 2")
        assert c.eval("q('[data-foley-audio]').duration") == 6
        c.eval("""(() => {
          const sliders = document.querySelectorAll('[data-foley-tracks] input');
          for (const [i, value] of [[1, -2], [5, 3]]) {
            sliders[i].value = value;
            sliders[i].dispatchEvent(new Event('input'));
          }
          q('[data-foley-project-save]').click();
        })()""")
        wait("q('[data-foley-status]').textContent.startsWith('已保存到项目')")
        saved = fs.latest(pid)
        rain = saved["revision"]
        assert saved["recipe"]["tracks"]["cup"]["level_db"] == -28
        assert saved["recipe"]["cues"][-1]["at"] == 3
        folder = fs.revision_dir(pid, rain)
        with wave.open(str(folder / "mix-thunder.wav")) as track:
            samples = array("h", track.readframes(track.getnframes()))
        assert max(samples[4*96000:5*96000]) > 300
        assert not any(samples[int(5.5*96000):]), "远雷尾音未按配方淡出"
        select(coast, 4)
        select(rain, 3)
        c.eval("q('[data-foley-tracks] button').click()")
        wait("q('[data-foley-audio]').readyState >= 2")
        c.eval("q('[data-new-comp]').click(); q('#cp-foley').checked=true")
        wait("!q('#cp-pre').textContent.includes('正在检查')")
        c.eval("q('[data-cp-ok]').click()")
        wait(f"fetch('/api/projects/{pid}/compositions').then(r=>r.json()).then(a=>a.length===1)")
        comp = bc.api(f"/api/projects/{pid}/compositions", token)[0]
        uri = f"/api/compositions/{comp['id']}"
        snapshot = bc.api(uri, token)["timeline"]["foley"]
        assert snapshot["revision"] == rain and len(snapshot["source_sha256"]) == 5
        # The worker must finish an already frozen job even after rollback.
        os.environ["FASTVIDEO_PILOT_FOLEY_V2"] = "0"
        assert worker.run_once("foley-v2-test") == comp["job_id"]
        complete = bc.api(uri, token)
        assert complete["status"] == "succeeded", complete.get("error")
        assert complete["timeline"]["foley"] == snapshot
        assert c.eval(f"fetch('{uri}/export-bundle.zip').then(r=>r.status)") == 422
        port = bc.mc.H.free_port()
        base = f"http://127.0.0.1:{port}"
        service = bc.mc.H.start_service(port)
        try:
            bc.mc.H.wait_http(base + "/api/health")
            bc.mc.go(c, base + "/#composition")
            wait("q('[data-foley-status]')?.textContent.includes('仅供回听')")
            c.eval("q('[data-foley]').open=true")
            assert c.eval("getComputedStyle(q('[data-foley-rain]')).display === 'none'")
            assert c.eval("q('#cp-foley').disabled && q('[data-foley-project-save]').disabled")
            c.eval("q('[data-foley-listen]').click()")
            wait("q('[data-foley-audio]').readyState >= 2")
            select(coast, 4)
            assert c.eval("!q('#cp-foley').disabled && !q('[data-foley-project-save]').disabled")
            verify_bundle(token, pid, comp, snapshot, base)
            for key in ("source-cup", "mix-thunder"):
                path = folder / f"{key}.wav"
                original = path.read_bytes()
                try:
                    path.unlink()  # Break any hard link before changing the test file.
                    path.write_bytes(original[:-4] + b"abcd")
                    assert c.eval(f"fetch('{uri}/export-bundle.zip').then(r=>r.status)") == 422
                finally:
                    path.write_bytes(original)
        finally:
            bc.mc.H.stop(service)
        print("OK 海岸旧版、雨夜试听与尾音、版本切换、动作与音量、关闭后真实 Worker、只读回听、签字工程包与校验")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutate-tail", action="store_true", help="在临时副本故意停用淡出，门禁必须失败")
    if parser.parse_args().mutate_tail:
        with bc.mutated_frontend("js/views/foley-render.js", "if (tail) gain *=", "if (false) gain *=") as copy:
            check(copy)
    else:
        check()
