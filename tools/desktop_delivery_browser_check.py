"""隔离的两版真实成片。Safari 只读自检与 Chrome 使用同一套页面断言。"""
import argparse
import hashlib
import json
import os
import shutil
import time
import urllib.request
import zipfile
from pathlib import Path

from desktop_composition_sample import seed_cut
from desktop_workspace_browser_check import SCRIPT, bc, seed
from view_density_browser_check import MEASURE

DELIVERY = ("origin", "inspect", "options", "archive", "earlier", "review", "progress")
MUTATIONS = ("js/views/delivery.js", "(!!older && !opts.allow_older)", "false")
EXPECTED = "历史版本必须先确认"


def seed_delivery(token, pid, eid, rows):
    from repositories.jobs import jobs
    from tests.test_composition import _approve

    sample = seed_cut(token, pid, eid, rows, with_subtitle=True)
    receipts = []
    for cid in (sample["first"], sample["version"]):
        route = f"/api/compositions/{cid}"
        row = bc.api(route, token)
        _approve(jobs.get(row["job_id"]), pid, bc.mc._admin_id())
        check = bc.api(route + "/quality", token, "POST", timeout=90)["report"]
        assert not check["errors"] and check["metrics"]["decoded"], check
        if check["warnings"]:
            bc.api(route + "/quality/confirm", token, "POST",
                   {"token": check["token"], "reason": "隔离夹具的提示仅用于测试复核和导出"})
        desk = bc.api(route + "/delivery", token)
        assert not desk["blockers"] and desk["cue_count"] == 1, desk
        payload = dict(proof=desk["proof"], label="初次交付" if cid == sample["first"] else "调色审看",
                       allow_older=True, subtitles=["srt"], profiles=[] if cid == sample["first"] else ["review"])
        receipts.append(bc.api(route + "/deliveries", token, "POST", payload, timeout=120)["id"])
    return {**sample, "d1": receipts[0], "d2": receipts[1]}


def delivery_probe():
    return ("\nwindow.prepParts=" + json.dumps(DELIVERY) + ";\n"
            + Path(__file__).with_name("desktop_delivery_probe.js").read_text())


def verify_package(token, sample, package_id, evidence):
    from composition.delivery_media import PROFILES
    from repositories import deliveries
    from composition import validators

    url = f"/api/deliveries/{package_id}/package.zip"
    target = bc.mc.TMP / "delivery.zip"
    req = urllib.request.Request(bc.BASE + url, headers={"Cookie": f"fv_session={token}"})
    with urllib.request.urlopen(req, timeout=60) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output)
    row = deliveries.get(package_id)
    assert validators.media_digest(target) == row["sha256"]
    with zipfile.ZipFile(target) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest == json.loads(row["manifest_json"])
        assert manifest["composition_id"] == sample["version"] and manifest["revision"] == 3
        assert manifest["options"]["label"] == "完整交付" and len(manifest["shots"]) == 6
        files = {f["path"]: f for f in manifest["files"]}
        assert set(archive.namelist()) == {"manifest.json", "交付清单.txt", *files}
        assert {"video/master.mp4", "subtitles/master.srt", "subtitles/master.vtt", "audio/mix.wav",
                "audio/dialogue.wav", "audio/narration.wav", "audio/music.wav", "audio/sfx.wav"} <= set(files)
        assert files["video/master.mp4"]["sha256"] == manifest["source_sha256"]
        for name, entry in files.items():
            data = archive.read(name)
            assert hashlib.sha256(data).hexdigest() == entry["sha256"] and len(data) == entry["bytes"]
            if name.endswith(".wav"):
                assert entry["duration_ms"] == files["video/master.mp4"]["duration_ms"]
        for key, size in PROFILES.items():
            video = files["video/" + key + ".mp4"]
            assert (video["width"], video["height"]) == size and video["has_audio"]
        assert "潮水的方向" in archive.read("subtitles/master.vtt").decode()
    if evidence:
        evidence.mkdir(parents=True, exist_ok=True)
        (evidence / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        shutil.copyfile(target, evidence / target.name)
    print("PASS", len(files), "份媒体 + 双清单", target.stat().st_size, row["sha256"], flush=True)


def execute(args, frontend=None):
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1")
    script = SCRIPT + "\nwindow.readPrepView=()=>" + MEASURE + ";\n" + delivery_probe()
    with bc.isolated_browser(script, frontend=frontend) as (c, token):
        sample = seed_delivery(token, *seed(token, args.tide))
        bc.viewport(c, args.width, 844 if args.width < 500 else round(args.width * .62))
        c.cmd("Page.bringToFront")
        c.cmd("Page.navigate", url=bc.BASE + "/")
        assert bc.wait_for(c, "visible(q('[data-map-project]'))")
        c.eval("window.prepArgs=" + json.dumps(sample))
        report = []
        for mode in ["day"] if args.mutation else ["day", "night"]:
            for name in DELIVERY:
                row = c.eval("window.probePreparation(window.prepArgs," + json.dumps(name) + "," + json.dumps(mode)
                             + ").catch(e=>({error:String(e),hash:location.hash,body:q('#view-root')?.innerText.slice(0,440),errors:window.__errs}))")
                print(name, row, flush=True)
                bc.capture(c, args.screenshots, f"{mode}-{name}", delay=420)
                assert not row.get("error"), row.get("error")
                assert row["small"] == 0 and row["spill"] == 0
                report.append(row)
        assert not args.mutation, "未检出历史版本保护回归"
        if args.screenshots:
            (args.screenshots/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        if args.read_only:
            return
        start = time.monotonic()
        c.eval("window.prepareShipment()")
        assert bc.wait_for(c, "!!q('[data-batch] details[open]')", timeout=130), c.eval(
            "[q('[data-ship-status]')?.innerText,q('[data-ship-next]')?.innerText,window.__errs]")
        package_id = c.eval("Number(q('[data-batch] details[open]').closest('[data-batch]').dataset.batch)")
        print("全规格含回执", round(time.monotonic() - start, 2), "s", flush=True)
        bc.capture(c, args.screenshots, "night-export")
        verify_package(token, sample, package_id, args.evidence)
        c.eval("q('[data-ship-build]').click()")
        assert bc.wait_for(c, "q('[data-ship-status]').textContent.includes('已复用') && !q('[data-ship-build]').disabled")
        assert c.eval("qa('[data-batch]').length===3 && window.__errs.length===0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tide", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--width", default=1470, type=int)
    parser.add_argument("--mutation", action="store_true")
    parser.add_argument("--read-only", action="store_true")
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend(*MUTATIONS) as frontend:
            try:
                execute(args, frontend)
            except AssertionError as exc:
                if str(exc) != "Error: " + EXPECTED:
                    raise
                print("已拦截", exc)
    else:
        execute(args)


if __name__ == "__main__":
    main()
