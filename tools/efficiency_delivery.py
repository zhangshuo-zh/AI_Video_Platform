"""在隔离短片制作回放中验证审核后的正式交付，工程包不能代替交付包。"""

import json
from zipfile import ZipFile

from journey_delivery import digest, file_digest


def verify_package(path, output, receipt, desk, comp):
    """核对浏览器实际下载内容、同版签字和两份清单。"""
    assert receipt["present"] and receipt["composition_id"] == comp["id"]
    assert path.stat().st_size == receipt["bytes"] and file_digest(path) == receipt["sha256"]
    with ZipFile(path) as archive:
        media = {"video/master.mp4": "review.mp4", "subtitles/master.srt": "review.srt"}
        names = archive.namelist()
        assert len(names) == 4 and set(names) == set(media) | {"manifest.json", "交付清单.txt"}
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest == receipt["manifest"]
        assert manifest["revision"] == receipt["revision"] == 1
        assert manifest["composition_id"] == comp["id"] == desk["composition_id"]
        assert manifest["mode"] == desk["mode"] == desk["target"] == "standard"
        assert manifest["latest_at_export"] == manifest["version"] == desk["latest"] == comp["version"]
        assert manifest["source_sha256"] == comp["sha256"] == desk["sha256"]
        for key in ("project_id", "episode_id", "job_id"):
            assert manifest[key] == comp[key]
        for key in ("quality", "sign_id", "signed_at", "caption_source"):
            assert manifest[key] == desk[key]
        assert manifest["options"] == {"profiles": [], "subtitles": ["srt"], "mix": False, "stems": [], "label": ""}
        assert len(manifest["shots"]) == comp["shot_count"] > 0
        for item, source in zip(manifest["shots"], comp["timeline"]["shots"], strict=True):
            for key in ("seq", "shot_id", "duration_ms"):
                assert item[key] == source[key]
            for key in ("job_id", "sha256"):
                assert item[key] == source["video"][key]
        plain = archive.read("交付清单.txt").decode()
        assert f"整片签字 #{desk['sign_id']} · 质检 {desk['quality']['checked_at']}" in plain
        assert len(manifest["files"]) == len(media) and {f["path"] for f in manifest["files"]} == set(media)
        for row in manifest["files"]:
            data = archive.read(row["path"])
            assert len(data) == row["bytes"] and digest(data) == row["sha256"]
            assert data == (output / media[row["path"]]).read_bytes(), row["path"]
            assert f"{row['sha256']}  {row['path']}  ({row['bytes']} B)" in plain
    return manifest


def finish(m, cid, jid, sha256, output):
    """从审核页进入最终交付，仅在本版质检通过且服务端允许时打包。"""
    if not __debug__:
        raise RuntimeError("交付测试必须开启断言。")
    base = f"/api/compositions/{cid}"
    m.stage("交付质检")
    m.click(f'[data-go-delivery="{cid}"]')
    m.wait(
        f"""q('[data-ship]')?.dataset.ship==='{cid}' && q('[data-quality-open]')?.disabled===false &&
        q('.ship-screen video')?.readyState>=2 && q('[data-ship-build]')?.disabled===true""",
        "已签的同一版进入交付，未质检不能打包",
    )
    m.track()
    comp = m.api(base)
    assert comp["id"] == cid and comp["job_id"] == jid and comp["sha256"] == sha256
    assert m.api(base + "/quality")["report"] is None
    m.click("[data-quality-open]")
    m.wait("visible(q('.dq-intro')) && !q('[data-dq-run]').disabled", "质检就绪")
    m.click("[data-dq-run]", decision="对本版运行逐帧质检")
    m.wait("visible(q('[data-dq-download]')) && qa('[data-dq-section]').length===6", "逐帧质检完成", timeout=60)
    quality = m.api(base + "/quality")
    assert quality["composition_id"] == cid and quality["sha256"] == sha256
    assert all(quality[k] == comp[k] for k in ("project_id", "episode_id", "job_id", "version"))
    report = quality["report"]
    (output / "quality.json").write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding="utf-8")
    m.screen("11-交付质检")
    assert not report["errors"] and not report["truncated"], report["findings"]
    assert not report["warnings"] and not report["findings"], ("交付暂停，需逐项人工复核提示", report["findings"])
    assert len(report["sections"]) == 6 and all(s["status"] == "pass" for s in report["sections"])
    metrics = report["metrics"]
    assert metrics["decoded"] and metrics["decoded_frames"] == metrics["frames"] > 0
    assert metrics["has_audio"] and metrics["has_video"] and "av_end_ms" in metrics
    m.click("[data-dq-close]")
    m.wait("q('[data-ship-build]')?.disabled===false && !q('[data-ship-refresh]').disabled", "本版已允许打包")

    m.stage("打包下载")
    desk = m.api(base + "/delivery")
    assert desk["signed"] and desk["sign_id"] and desk["proof"] and not desk["blockers"] and not desk["history"]
    assert desk["composition_id"] == cid and desk["sha256"] == sha256 and desk["latest"] == comp["version"]
    assert desk["quality"]["checked_at"] == report["checked_at"] and desk["caption_source"] == "sidecar"
    assert m.c.eval("qa('.ship-form input[type=checkbox]:checked').map(x=>x.value)") == ["srt"]
    m.click("[data-ship-build]", decision="核对当版母版与独立 SRT 并打包")
    m.wait("visible(q('[data-ship-download]')) && !q('[data-ship-refresh]').disabled", "交付回执就绪", timeout=60)
    fresh = m.api(base + "/delivery")
    assert fresh["proof"] == desk["proof"] and not fresh["blockers"]
    receipt, = fresh["history"]
    assert m.c.eval("q('[data-dh-log-count]').textContent==='0'")
    path = m.download(f'[data-ship-download="{receipt["id"]}"]', "delivery.zip")
    assert m.c.eval("q('[data-dh-log-count]').textContent==='1' && q('[data-dh-attempts]').textContent==='已发起 1 次'")
    m.screen("12-交付清单")
    manifest = verify_package(path, output, receipt, desk, comp)
    return {
        "id": receipt["id"], "revision": receipt["revision"], "sha256": receipt["sha256"],
        "bytes": receipt["bytes"], "source_sha256": sha256, "files": manifest["files"],
        "quality": desk["quality"], "sign_id": desk["sign_id"],
    }
