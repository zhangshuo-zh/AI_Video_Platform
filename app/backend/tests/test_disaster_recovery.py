"""整站备份故障注入。所有恢复目标均在本用例新建的目录。"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import backup


def point_at(monkeypatch, base):
    for key, name in (("DB_PATH", "platform.db"), ("FILES_DIR", "files"),
                      ("WORKSPACE_DIR", "workspace"), ("JOBS_DIR", "jobs")):
        monkeypatch.setattr(backup, key, base / name)
    monkeypatch.setenv("FASTVIDEO_SHOT_DETAIL_DIR", str(base / "shot_qc"))
    monkeypatch.setattr(backup.config, "SHOT_DETAIL_DIR", base / "shot_qc")


@pytest.fixture
def site(monkeypatch, tmp_path):
    live = tmp_path / "live"
    point_at(monkeypatch, live)
    for folder in ("workspace", "files", "jobs", "inbox", "unapplied", "shot_qc"):
        (live / folder).mkdir(parents=True)
        (live / folder / "样本").write_bytes(b"abc")
    with closing(sqlite3.connect(backup.DB_PATH)) as db, db:
        db.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO schema_version VALUES(114)")
        db.execute("CREATE TABLE job (id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO job VALUES(7)")
    for name in ("training-cloud.json", ".platform.db.gemini-models.json"):
        (live / name).write_bytes(b"{}")
        (live / name).chmod(0o600)
    return live, backup.create(tmp_path / "snapshot")


def test_empty_destination_and_models(site, tmp_path, monkeypatch):
    live, source = site
    target = tmp_path / "clean"
    point_at(monkeypatch, target)
    assert backup.restore(source, yes=True) is None
    assert not list(target.glob("restore-safety-*"))
    for item in live.rglob("*"):
        if item.is_file() and item.name != "platform.db":
            assert (target / item.relative_to(live)).read_bytes() == item.read_bytes()
    assert not (target / "training-cloud.json").stat().st_mode & 0o077
    with closing(sqlite3.connect(backup.DB_PATH)) as db:
        assert db.execute("SELECT * FROM job").fetchall() == [(7,)]


@pytest.mark.parametrize("part", ["files", "jobs", "workspace", "inbox", "unapplied", "shot_qc"])
def test_equal_size_corruption_is_rejected(site, part):
    live, source = site
    (source / part / "样本").write_bytes(b"XYZ")
    with pytest.raises(RuntimeError):
        backup.restore(source, yes=True)
    assert not list(live.glob("restore-safety-*"))
    assert (live / part / "样本").read_bytes() == b"abc"


def test_rename_and_missing_index(site):
    live, source = site
    original = source / "files" / "样本"
    changed = original.rename(original.with_name("同名数"))
    with pytest.raises(RuntimeError):
        backup.verify(source)
    changed.rename(original)
    (source / "payload.jsonl").unlink()
    with pytest.raises(RuntimeError):
        backup.verify(source)


def test_missing_db_never_clobbers_data(site):
    live, source = site
    backup.DB_PATH.unlink()
    with pytest.raises(RuntimeError):
        backup.restore(source, yes=True)
    assert not backup.DB_PATH.exists()
    assert (live / "files" / "样本").read_bytes() == b"abc"


def test_reject_links_before_copying(site, tmp_path):
    live, _ = site
    (live / "jobs" / "link").symlink_to(live / "training-cloud.json")
    with pytest.raises(RuntimeError):
        backup.create(tmp_path / "broken")
    assert not (tmp_path / "broken").exists()


def test_legacy_compatible_without_erasing_extras(site):
    live, root = site
    manifest = root / "manifest.json"
    fields = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({k: fields[k] for k in (
        "schema_version", "file_counts", "db_bytes", "db_sha256", "source", "created_at"
    )}))
    (root / "payload.jsonl").unlink()
    (live / "training-cloud.json").write_bytes(b"local")
    backup.restore(root, yes=True)
    assert (live / "training-cloud.json").read_bytes() == b"local"
    assert backup.verify(root)["format_version"] == 1


def test_rollback_after_partial_switch(site, monkeypatch):
    live, source = site
    for folder in ("files", "workspace", "jobs"):
        (live / folder / "样本").write_bytes(b"new")
    (live / "training-cloud.json").write_bytes(b"new")
    real = Path.rename
    failed = False

    def fail_once(self, target):
        nonlocal failed
        if target == live / "jobs" and not failed:
            failed = True
            raise OSError("模拟切换失败")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", fail_once)
    with pytest.raises(OSError, match="模拟切换"):
        backup.restore(source, yes=True)
    assert failed and backup.DB_PATH.is_file()
    for folder in ("files", "workspace", "jobs"):
        assert (live / folder / "样本").read_bytes() == b"new"
    assert (live / "training-cloud.json").read_bytes() == b"new"
    assert backup.verify(next(live.glob("restore-safety-*")))["integrity"] == "ok"


def test_incomplete_redirect_and_stale_wal(site, tmp_path, monkeypatch):
    live, source = site
    monkeypatch.setattr(backup.config, "BASE_DIR", tmp_path / "installation")
    monkeypatch.setattr(backup, "JOBS_DIR", backup.config.BASE_DIR / "data" / "jobs")
    with pytest.raises(RuntimeError, match="混用"):
        backup.restore(source, yes=True)
    point_at(monkeypatch, tmp_path / "new")
    backup.DB_PATH.parent.mkdir()
    wal = Path(str(backup.DB_PATH) + "-wal")
    wal.write_bytes(b"residual")
    with pytest.raises(RuntimeError, match="残留"):
        backup.restore(source, yes=True)
    assert wal.read_bytes() == b"residual" and not backup.DB_PATH.exists()


def test_staged_copy_must_pass_before_switch(site, monkeypatch):
    live, source = site
    before = live / "files" / "样本"
    before.write_bytes(b"new")
    copy_part = backup.payload.copy_part

    def corrupt(name, src, dst):
        copy_part(name, src, dst)
        if src == source / "files":
            (dst / "样本").write_bytes(b"bad")

    monkeypatch.setattr(backup.payload, "copy_part", corrupt)
    with pytest.raises(RuntimeError, match="内容"):
        backup.restore(source, yes=True)
    assert before.read_bytes() == b"new"
    assert backup.DB_PATH.exists()


def test_additional_site_and_model_checksum(site):
    _, root = site
    manifest = root / "manifest.json"
    meta = json.loads(manifest.read_text())
    code = root / "site"
    code.mkdir()
    (code / "run.sh").write_bytes(b"code")
    meta["site_sha256"] = backup.payload.fingerprint({"site": code})[1]
    manifest.write_text(json.dumps(meta))
    assert backup.verify(root)["format_version"] == 2
    (code / "run.sh").write_bytes(b"oops")
    with pytest.raises(RuntimeError):
        backup.verify(root)
    (code / "run.sh").write_bytes(b"code")
    (root / "training-cloud.json").chmod(0o644)
    with pytest.raises(RuntimeError):
        backup.verify(root)


def test_missing_config_removed_only_after_safety(site, tmp_path):
    live, _ = site
    config = live / "training-cloud.json"
    config.unlink()
    source = backup.create(tmp_path / "without-node")
    config.write_bytes(b"new")
    safety = backup.restore(source, yes=True)
    assert not config.exists()
    assert (safety / "training-cloud.json").read_bytes() == b"new"
    backup.restore(safety, yes=True)
    assert config.read_bytes() == b"new"


def test_manifest_downgrade_and_row_counts(site):
    _, source = site
    path = source / "manifest.json"
    fields = json.loads(path.read_text())
    path.write_text(json.dumps({**fields, "format_version": 1}))
    with pytest.raises(RuntimeError):
        backup.verify(source)
    fields["table_counts"]["job"] += 1
    path.write_text(json.dumps(fields))
    with pytest.raises(RuntimeError, match="行数"):
        backup.verify(source)
