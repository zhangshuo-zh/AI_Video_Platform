"""设置工作区接口、审批边界与备份恢复。只使用测试库及 tmp_path。"""

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing

import pytest

import backup
from repositories import config_log, settings_history
from repositories.users import users


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    database = tmp_path / "platform.db"
    with closing(sqlite3.connect(database)) as c, c:
        c.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY)")
        c.execute("INSERT INTO schema_version VALUES(113)")
        c.execute("CREATE TABLE demo (content TEXT)")
        c.execute("INSERT INTO demo VALUES('before')")
    monkeypatch.setattr(backup, "DB_PATH", database)
    for attr in ("FILES_DIR", "JOBS_DIR", "WORKSPACE_DIR"):
        folder = tmp_path / attr
        folder.mkdir()
        monkeypatch.setattr(backup, attr, folder)
    return tmp_path


def test_inventory_permissions_and_snapshot_round_trip(snapshots, as_role):
    with as_role("viewer") as c:
        for verb, url in (
            ("GET", "operations"),
            ("GET", "backups"),
            ("POST", "backups/database"),
            ("POST", "backups/local.sample/verify"),
        ):
            assert c.request(verb, "/api/system/" + url).status_code == 403
    assert not (snapshots / "backups").exists()
    with as_role("admin") as c:
        assert c.get("/api/system/backups").json()["items"] == []
        key = c.post("/api/system/backups/database").json()["id"]
        row = c.get("/api/system/backups").json()["items"][0]
        assert row["id"] == key and row["kind"] == "database" and row["can_verify"]
        report = c.post(f"/api/system/backups/{key}/verify").json()
        assert report["counts"] is None and report["schema_version"] == 113
        assert str(snapshots) not in str(row) + str(report)
        folder = snapshots / "backups" / row["name"]
        with pytest.raises(RuntimeError):
            backup.restore(folder, yes=True)
        (folder / "platform.db").write_bytes(b"corrupt")
        rejected = c.post(f"/api/system/backups/{key}/verify")
        assert rejected.status_code == 422 and str(snapshots) not in rejected.text
        assert c.post(f"/api/system/backups/{key}/restore").status_code in (404, 405)


def test_legacy_receipt_same_guards_and_no_downgrade(snapshots, as_role):
    folder = snapshots / "backups" / "legacy-123"
    folder.mkdir(parents=True)
    db = folder / "platform.db"
    db.write_bytes(backup.DB_PATH.read_bytes())
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    item = "local." + folder.name
    assert not backup.inventory()["items"][0]["can_verify"]
    receipt = folder / "核验.json"
    receipt.write_text(json.dumps({"sha256": digest, "host": "private-host"}))
    with as_role("admin") as c:
        path = f"/api/system/backups/{item}/verify"
        result = c.post(path)
        assert result.status_code == 200
        assert result.json()["kind"] == "database" and result.json()["counts"] is None
        assert "private-host" not in result.text
        checksum = folder / "SHA256SUMS"
        checksum.write_text("0" * 64 + "  platform.db")
        assert c.post(path).status_code == 422
        checksum.write_text(digest + "  platform.db")
        assert c.post(path).status_code == 200
        receipt.write_text('{"sha256":"broken"}')
        assert c.post(path).status_code == 422
        receipt.write_text("[]")
        assert c.post(path).status_code == 422


def test_backup_boundary_does_not_follow_links(snapshots):
    outside = snapshots / "other"
    outside.mkdir()
    folder = snapshots / "backups"
    folder.mkdir()
    db = outside / "platform.db"
    db.write_bytes(backup.DB_PATH.read_bytes())
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    (outside / "SHA256SUMS").write_text(digest + "  platform.db")
    (folder / "shortcut").symlink_to(outside, target_is_directory=True)
    assert not backup.inventory()["items"]
    for key in (
        "local.shortcut",
        "local...",
        "local.../other",
        "safety.other",
        "local./etc",
        "wrong.sample",
    ):
        with pytest.raises(ValueError):
            backup.verify_managed(key)
    (folder / "shortcut").unlink()
    folder.rmdir()
    folder.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError):
        backup.snapshot_database()


def test_empty_folder_missing_is_rejected_before_restore(snapshots):
    folder = backup.create()
    (folder / "files").rmdir()
    with closing(sqlite3.connect(backup.DB_PATH)) as c, c:
        c.execute("UPDATE demo SET content='live'")
    with pytest.raises(RuntimeError):
        backup.restore(folder, yes=True)
    with closing(sqlite3.connect(backup.DB_PATH)) as c:
        assert c.execute("SELECT content FROM demo").fetchone() == ("live",)
    (folder / "files").symlink_to(backup.FILES_DIR, target_is_directory=True)
    with pytest.raises(RuntimeError):
        backup.verify(folder)


def test_restore_safety_can_be_verified_and_recovered(snapshots):
    target = backup.create()
    assert backup.verify_managed("local." + target.name)["counts"]["jobs"] == 0
    with pytest.raises(RuntimeError):
        backup.create(target)
    (backup.FILES_DIR / "current.txt").write_text("keep")
    safety = backup.restore(target, yes=True)
    report = backup.verify_managed("safety." + safety.name)
    assert report["counts"]["files"] == 1
    assert not (backup.FILES_DIR / "current.txt").exists()
    backup.restore(safety, yes=True)
    assert (backup.FILES_DIR / "current.txt").read_text() == "keep"


def test_unmerged_wal_cannot_be_ignored(snapshots):
    target = backup.create()
    (target / "platform.db-wal").write_bytes(b"unverified")
    with pytest.raises(RuntimeError):
        backup.restore(target, yes=True)


def test_events_partition_cursor_and_payload(as_role):
    who = as_role.id("admin")
    settings_history.note(who, "path_set", "FFMPEG_BIN")
    settings_history.note(who, "user_disable", "20")
    config_log.record(
        "model_policy", "text", "update", "private summary", {"raw": "private payload"}, who
    )
    with as_role("admin") as c:
        logs = c.get("/api/system/operations").json()["items"]
        first = logs[0]
        assert first["target"] == "20" and first["actor"] == who
        assert (
            c.get("/api/system/operations", params={"before_id": first["id"]}).json()["items"][0]
            == logs[1]
        )
        data = c.get("/api/system/operations?source=config")
        assert data.json()["items"][0]["category"] == "model"
        assert "private" not in data.text and "payload" not in data.text
        assert c.get("/api/system/operations?source=invalid").status_code == 422
    redacted = settings_history.page("settings", None, False)
    assert redacted["items"][0]["action"] == "path_set"
    assert all(not r["actor"] and r["category"] not in ("user", "role") for r in redacted["items"])


def test_stale_role_write_rejected_and_no_false_history(as_role):
    with as_role("admin") as c:
        role = next(x for x in c.get("/api/roles").json() if x["code"] == "viewer")
        url = "/api/roles/%s/permissions" % role["id"]
        perms = role["permissions"]
        assert (
            c.put(url, json={"permissions": perms, "expected_permissions": perms[::-1]}).status_code
            == 200
        )
        latest = c.get("/api/system/operations").json()["items"][0]
        assert latest["action"] == "role_permissions" and latest["target"] == str(role["id"])
        assert c.put(url, json={"permissions": [], "expected_permissions": []}).status_code == 409
        assert c.get("/api/system/operations").json()["items"][0] == latest
        assert next(x for x in c.get("/api/roles").json() if x["id"] == role["id"]) == role


def test_account_precondition_and_no_password_in_log(as_role):
    with as_role("admin") as c:
        pw = "T" + uuid.uuid4().hex
        item = c.post(
            "/api/users",
            json={"username": uuid.uuid4().hex[:10], "password": pw, "roles": ["viewer"]},
        ).json()
        uid = item["id"]
        try:
            url = f"/api/users/{uid}/roles"
            assert (
                c.put(url, json={"roles": ["editor"], "expected_roles": ["viewer"]}).status_code
                == 200
            )
            assert c.put(url, json={"roles": [], "expected_roles": ["viewer"]}).status_code == 409
            assert users.roles_for(uid) == ["editor"] or set(users.roles_for(uid)) == {"editor"}
            history = c.get("/api/system/operations")
            assert history.json()["items"][0]["action"] == "user_roles"
            assert pw not in history.text and item["username"] not in history.text
        finally:
            users.delete(uid)
