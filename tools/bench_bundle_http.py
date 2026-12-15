"""隔离服务端到端测量本机工程包导出 RSS 增量，客户端分块读到磁盘。"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

import _harness as H


def rss_mib(pid: int) -> float:
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])) / 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mib", type=int, default=1024)
    size = parser.parse_args().mib
    folder = H.temp_dir("fv-export-http-")
    if size <= 0 or shutil.disk_usage(folder).free < (size * 3 + 128) * 1024**2:
        parser.error("请检查媒体大小与临时目录空间")
    for key, name in {"DB": "test.db", "FILES": "files", "JOBS": "jobs", "WORKSPACE": "workspace"}.items():
        os.environ["FASTVIDEO_" + key] = str(folder / name)
    H.prepare_backend_db(folder / "test.db", copy_live=False)
    sys.path.insert(0, str(H.BACKEND))
    from asset_detail_triage_browser_check import _admin_id, mint_admin_session
    from repositories.compositions import compositions
    from repositories.content import episodes
    from repositories.projects import projects
    from security import new_session_token

    uid = _admin_id()
    token, digest = new_session_token()
    mint_admin_session(digest, uid)
    pid = projects.create("导出基准", "", [], uid)["id"]
    eid = episodes.create(pid, "测试")["id"]
    src = folder / "files" / "sample.mp4"
    src.parent.mkdir(exist_ok=True)
    with src.open("wb") as stream:
        stream.truncate(size * 1024**2)
    shot = {"seq": 1, "duration_ms": 1000, "video": {"path": src.name, "source_root": "files"}}
    cid = compositions.create(project_id=pid, episode_id=eid, version=1, pipeline_run_id=None,
                              timeline={"shots": [shot]}, params={}, job_id=None, created_by=uid)["id"]
    port = H.free_port()
    base = f"http://127.0.0.1:{port}/api"
    server = H.start_service(port)
    try:
        H.wait_http(base + "/health")
        request = urllib.request.Request(f"{base}/compositions/{cid}/export-bundle.zip",
                                         headers={"Cookie": "fv_session=" + token})
        samples = [rss_mib(server.pid)]
        stop = threading.Event()

        def monitor():
            while not stop.wait(.05):
                samples.append(rss_mib(server.pid))

        thread = threading.Thread(target=monitor)
        thread.start()
        archive = folder / "received.zip"
        try:
            start = time.perf_counter()
            with urllib.request.urlopen(request, timeout=180) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out, 1024**2)
            elapsed = time.perf_counter() - start
        finally:
            stop.set()
            thread.join()
        with zipfile.ZipFile(archive) as bundle, src.open("rb") as original:
            media = next(i for i in bundle.infolist() if i.filename.endswith(".mp4"))
            assert media.compress_type == zipfile.ZIP_STORED
            with bundle.open(media) as received:
                assert hashlib.file_digest(received, "sha256").digest() == hashlib.file_digest(original, "sha256").digest()
            assert {"draft_content.json", "timeline.fcpxml"} <= set(bundle.namelist())
        delta = max(samples) - samples[0]
        print(f"{size} MiB HTTP {elapsed:.2f}s, server RSS +{delta:.2f} MiB, {len(samples)} samples")
        assert len(samples) > 1 and delta < 128
    finally:
        H.stop(server)


if __name__ == "__main__":
    main()
