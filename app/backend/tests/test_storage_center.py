"""Cross-check project, storage and GC decisions on disposable files only."""

import os

import pytest

import config
import diskplan
import jobfiles
from db import get_conn
from repositories.jobs import jobs


@pytest.fixture
def lab(fresh_project, tmp_path, monkeypatch):
    pid = fresh_project()
    monkeypatch.setattr(jobfiles, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(config, "FILES_DIR", tmp_path / "files")
    for k in ("CHECKPOINTS", "LORA_DIR", "DOWNLOAD_DIR"):
        monkeypatch.setenv("FASTVIDEO_" + k, str(tmp_path / k))
    return pid


def output(pid, name="draft-old.png", provider="mock", content=b"photo"):
    jid = jobs.create(
        dict(
            project_id=pid,
            execution_mode="local",
            capability="image",
            kind="image",
            provider_code=provider,
            model_code="sample",
        )
    )["id"]
    path = jobfiles.ensure_dirs(jid)[1] / name
    path.write_bytes(content)
    os.utime(path, (1, 1))
    with get_conn() as c:
        c.execute("UPDATE job SET status='failed' WHERE id=?", (jid,))
    return jid, path


def test_pin_protects_whole_job_even_after_global_preview(lab, as_role):
    jid, source = output(lab)
    peer = source.with_name("fail.png")
    peer.write_bytes(b"peer")
    url = f"/api/workbench/{lab}/storage"
    with as_role("admin") as c:
        item = next(r for r in c.get(url).json()["items"] if r["name"] == source.name)
        assert diskplan.gc_preview(lab)["candidate_count"] == 1
        data = dict(job=jid, name=source.name, proof=item["proof"])
        assert c.post(url, json=dict(data, action="pin")).status_code == 200
        assert (
            diskplan.gc_preview()["candidate_count"]
            == diskplan.cache_usage()["candidate_count"]
            == 0
        )
        assert diskplan.gc_execute(job_ids=[jid])["skipped_job_ids"] == [jid]
        assert source.exists() and peer.exists()
        assert c.post(url, json=dict(data, action="unpin")).status_code == 200
        assert diskplan.gc_preview(lab)["candidate_count"] == 1


def test_recovery_collision_and_size(lab, as_role):
    jid, source = output(lab)
    url = f"/api/workbench/{lab}/storage"
    with as_role("admin") as c:
        item = c.get(url).json()["items"][0]
        data = dict(job=jid, name=source.name, proof=item["proof"])
        assert c.post(url, json=dict(data, action="isolate")).status_code == 200
        row = c.get(url).json()["items"][0]
        assert row["archived"] and row["bytes"] == 5 and row["recoverable"]
        source.write_bytes(b"other")
        rows = c.get(url).json()["items"]
        assert not next(r for r in rows if r["archived"])["recoverable"]
        assert diskplan.gc_preview(lab)["candidate_count"] == 0
        assert c.post(url, json=dict(data, action="restore")).status_code == 409
        assert source.read_bytes() == b"other"
        source.unlink()
        assert c.post(url, json=dict(data, action="restore")).status_code == 200
        assert source.read_bytes() == b"photo"
        assert c.get(url).json()["items"][0]["pinned"]
        assert not diskplan.gc_preview(lab)["items"]


def test_protected_training_and_links(lab):
    output(lab, "weights.safetensors", "sd-scripts")
    output(lab, "comparison.png", "lora-compare")
    output(lab, "draft-export.onnx")
    _, hard = output(lab, "link.png")
    os.link(hard, hard.with_name("another.png"))
    assert not diskplan.gc_preview(lab)["items"]
    assert diskplan.cache_usage()["reclaimable_bytes"] == 0


def test_change_after_preview_skipped(lab, as_role):
    jid, path = output(lab)
    keep, _ = output(lab)
    with as_role("admin") as c:
        preview = c.get(f"/api/system/gc-preview?project_id={lab}").json()
        proofs = {str(r["job_id"]): r["proof"] for r in preview["items"]}
        assert len(proofs) == 2
        path.write_bytes(b"other")
        late = path.with_name("late.png")
        late.write_bytes(b"new")
        reply = c.post(
            "/api/system/gc-execute", json=dict(project_id=lab, job_ids=[jid, keep], proofs=proofs)
        )
        assert reply.status_code == 200
        assert reply.json()["skipped_job_ids"] == [jid] and reply.json()["deleted_jobs"] == 1
        assert path.read_bytes() == b"other" and late.exists()
        assert c.post("/api/system/gc-execute", json={}).status_code == 422
        assert path.exists()


def test_inventory_excludes_links_and_foreign_refs(lab, as_role, tmp_path):
    from repositories.content import assets

    folder = tmp_path / "CHECKPOINTS"
    folder.mkdir()
    weight = folder / "main.safetensors"
    weight.write_bytes(b"model")
    os.link(weight, folder / "copy.ckpt")
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "do-not-show.pt").write_bytes(b"private")
    (folder / "alias").symlink_to(outside, target_is_directory=True)
    (folder / "link.pt").symlink_to(outside / "do-not-show.pt")
    (tmp_path / "LORA_DIR").mkdir()
    (tmp_path / "LORA_DIR" / "trial.pt").write_bytes(b"a")
    aid = assets.create(lab, "character", "角色", "", "", [])["id"]
    base = config.FILES_DIR / str(aid)
    base.mkdir(parents=True)
    (base / "valid.png").write_bytes(b"img")
    (base / "shared.png").symlink_to(weight)
    import json

    with get_conn() as conn:
        refs = [f"{aid}/valid.png", f"{aid}/valid.png", f"{aid}/shared.png", "999999/foreign.png"]
        conn.execute("UPDATE asset SET ref_images=? WHERE id=?", (json.dumps(refs), aid))
    with as_role("admin") as c:
        reply = c.get(f"/api/workbench/storage/inventory?weights=true&project_id={lab}")
        assert reply.status_code == 200
        assert str(tmp_path) not in reply.text and "do-not-show" not in reply.text
        assert [r["bytes"] for r in reply.json()["items"]] == [5, 1]
        all_refs = c.get(f"/api/workbench/{lab}/storage").json()["assets"][0]["files"]
        assert all_refs == [dict(name="shared.png", bytes=None), dict(name="valid.png", bytes=3)]


def test_clear_memory_requires_explicit_confirmation(lab, as_role, tmp_path):
    import image_previews
    from PIL import Image

    path = tmp_path / "source.png"
    Image.new("RGB", (32, 32)).save(path)
    original = path.read_bytes()
    image_previews._webp(path, (1,))
    endpoint = "/api/workbench/storage/clear-previews"
    with as_role("admin") as c:
        assert c.get("/api/workbench/storage/inventory").json()["thumbnails"]["count"] > 0
        assert c.post(endpoint).status_code == 422
        assert c.post(endpoint + "?confirm=thumbnails").json()["count"] == 0
        assert original == path.read_bytes()


def test_gc_changed_under_lock(lab, monkeypatch):
    jid, path = output(lab)
    before = diskplan._gc_scan

    def swap(pid):
        result = before(pid)
        path.write_bytes(b"changed")
        return result

    monkeypatch.setattr(diskplan, "_gc_scan", swap)
    result = diskplan.gc_execute(project_id=lab, job_ids=[jid])
    assert result["skipped_job_ids"] == [jid] and not result["deleted_files"]
    assert path.read_bytes() == b"changed"


def test_tampered_recovery(lab, as_role):
    jid, source = output(lab)
    url = f"/api/workbench/{lab}/storage"
    with as_role("admin") as c:
        item = c.get(url).json()["items"][0]
        data = dict(job=jid, name=source.name, proof=item["proof"])
        assert c.post(url, json=dict(data, action="isolate")).status_code == 200
        isolated = next((jobfiles.JOBS_DIR / ".isolated").iterdir())
        isolated.write_bytes(b"bad")
        assert c.post(url, json=dict(data, action="restore")).status_code == 409
        assert not source.exists() and isolated.read_bytes() == b"bad"


def test_gc_honours_temp_window_and_hidden_targets(lab):
    jid, path = output(lab, "preview-new.png")
    os.utime(path, None)
    assert not diskplan.gc_preview(lab)["items"]
    assert not diskplan.cache_usage()["candidate_count"]
    for n in range(11):
        (path.parent / f"test-{n:02d}.png").write_bytes(b"x")
    item = diskplan.gc_preview(lab)["items"][0]
    assert len(item["files"]) == 8 and item["file_count"] == 11
    (path.parent / "test-10.png").write_bytes(b"y")
    assert diskplan.gc_execute(project_id=lab, job_ids=[jid], proofs={str(jid): item["proof"]})[
        "skipped_job_ids"
    ] == [jid]
    assert path.exists() and len(list(path.parent.iterdir())) == 12


def test_cross_project_asset_added_after_preview_protects_both_paths(lab, fresh_project, as_role):
    import json
    from repositories.content import assets

    jid, path = output(lab)
    url = f"/api/workbench/{lab}/storage"
    with as_role("admin") as c:
        item = c.get(url).json()["items"][0]
        proof = diskplan.gc_preview(lab)["items"][0]["proof"]
        aid = assets.create(fresh_project(), "scene", "存档引用", "", "", [])["id"]
        with get_conn() as db:
            db.execute(
                "UPDATE asset SET ref_images=? WHERE id=?",
                (json.dumps([f"{jid}/outputs/{path.name}"]), aid),
            )
        assert (
            c.post(
                url, json=dict(action="isolate", job=jid, name=path.name, proof=item["proof"])
            ).status_code
            == 409
        )
        assert diskplan.gc_execute(project_id=lab, job_ids=[jid], proofs={str(jid): proof})[
            "skipped_job_ids"
        ] == [jid]
        assert not diskplan.cache_usage()["candidate_count"]
        assert path.read_bytes() == b"photo"
