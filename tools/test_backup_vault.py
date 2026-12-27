"""专属临时目录。使用真实 restic/age，完成错误密钥、篡改及定时任务验证。"""
import contextlib
from datetime import datetime
import plistlib
import subprocess
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import backup_vault as vault, backup_service as service, backup_portable as portable
else:
    import backup_vault as vault
    import backup_service as service
    import backup_portable as portable

site = vault.site


class Sandbox(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix="fv-vault-test-")
        self.addCleanup(area.cleanup)
        self.home = Path(area.name).resolve()
        self.store = vault.Vault(self.home / "vault", self.home / "keys", self.home / "work")
        self.data = self.home / "data"
        self.data.mkdir()
        for k, v in {"DB_PATH": "platform.db", "FILES_DIR": "files",
                     "WORKSPACE_DIR": "workspace", "JOBS_DIR": "jobs"}.items():
            self.enterContext(patch.object(site.backup, k, self.data / v))
        self.enterContext(patch.dict(vault.os.environ, {"FASTVIDEO_SHOT_DETAIL_DIR": ""}))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        site.backup.JOBS_DIR.mkdir()
        self.proof = site.backup.JOBS_DIR / "proof.txt"
        self.proof.write_text("isolated-original-data")
        self.enterContext(patch.object(site, "code_files", self.sources))
        with contextlib.closing(sqlite3.connect(site.backup.DB_PATH)) as db:
            db.executescript("""
                CREATE TABLE schema_version(version INTEGER);
                INSERT INTO schema_version VALUES(114);
                CREATE TABLE worker_node(id INTEGER PRIMARY KEY AUTOINCREMENT,heartbeat_at,resources_json);
                CREATE TABLE worker_state(id INTEGER PRIMARY KEY,heartbeat_at);
                CREATE TABLE job(id INTEGER PRIMARY KEY,status,log_path,result_paths_json);
                INSERT INTO job VALUES(1,'succeeded',NULL,'["proof.txt","missing.txt"]');
                CREATE TABLE asset(id, ref_images);
                CREATE TABLE asset_variant(id, ref_images);
                CREATE TABLE document(rel_path);
                CREATE TABLE training_supplement(ref);
                CREATE TABLE asset_generation_step(imported_path, imported_sha256);
                CREATE TABLE composition(output_path, sha256);
                CREATE TABLE image_reference_source(source, source_id, path);
                CREATE TABLE audio_clip(id,path);
                CREATE TABLE project(id,cover_path);
                CREATE TABLE shot(id,first_frame_image,last_frame_image);
                CREATE TABLE delivery_package(id,project_id,episode_id,archive_key,sha256);
            """)
            for table in ("pipeline_run", "season_run", "agent_run"):
                db.execute(f"CREATE TABLE {table}(cancelled,paused,finished_at)")
        self.seed = site.create()
        self.sha = site.payload.sha256(self.seed / "manifest.json")

    def sources(self):
        for rel in ("app/backend/backup_files.py", "app/backend/main.py", "app/backend/worker.py",
                    "app/backend/requirements.txt", "app/run.sh", "app/frontend/index.html",
                    "tools/site_recovery.py"):
            yield site.ROOT / rel, Path(rel)

    def test_encrypted_backup_and_drill(self):
        with self.store.lock():
            self.store.initialize(self.seed, self.sha)
            with self.assertRaises(vault.Failure):
                self.store.initialize(self.seed, self.sha)
            item = self.store.capture()
            self.assertEqual(self.store.snapshots()[0]["id"], item["id"])
            self.assertEqual(self.store.drill(item)["rounds"], 3)
            self.assertFalse(list(self.store.scratch.iterdir()))
            self.assertEqual(self.proof.read_text(), "isolated-original-data")
            self.assertFalse(any(b"isolated-original-data" in f.read_bytes()
                                 for f in self.store.repo.rglob("*") if f.is_file()))
            password = self.store.password.read_bytes()
            self.store.password.write_bytes(b"wrong")
            with self.assertRaises(vault.Failure):
                self.store.snapshots()
            self.store.password.write_bytes(password)
            pack = next((self.store.repo / "data").glob("*/*"))
            self.assertTrue(pack.is_relative_to(self.home))
            pack.chmod(0o600)
            pack.write_bytes(b"damaged")
            with self.assertRaises(vault.Failure):
                self.store.check()

    def test_calendar_and_launchd_local_only(self):
        morning = datetime(2026, 12, 27, 3, 14)
        self.assertEqual(service.periods(morning)["backup"], "2026-12-26")
        self.assertEqual(service.periods(morning.replace(minute=15))["backup"], "2026-12-27")
        self.assertEqual(service.periods(morning)["drill"], "2026-12-20")
        self.assertEqual(service.periods(morning.replace(hour=4, minute=15))["drill"], "2026-12-27")
        self.assertNotEqual(service.periods(morning.replace(hour=6))["audit"],
                            service.periods(morning.replace(hour=6, minute=15))["audit"])
        values = plistlib.loads(service.plist())
        self.assertEqual(values["ProgramArguments"][-1], "tick")
        self.assertIn("-i", values["ProgramArguments"])
        self.assertNotIn("drive", str(values).lower())

    def test_schedule_skips_duplicates_and_retries_only_failed(self):
        today = datetime(2026, 12, 27, 5, 0)
        history = []
        def attempt(v, key, state):
            history.append(key)
            if history == ["audit", "backup"]:
                raise vault.Failure("temporary")
            return {"id": "a" * 64}
        with self.store.lock(), patch.object(service, "execute", side_effect=attempt):
            self.assertEqual(service.run(self.store, "tick", today), 1)
            self.assertEqual(service.run(self.store, "tick", today), 0)
            self.assertEqual(service.run(self.store, "tick", today), 0)
            self.assertEqual(history, ["audit", "backup", "drill", "backup"])
            service.run(self.store, "tick", today.replace(hour=7))
            self.assertEqual(history[-1], "audit")
            self.assertEqual(len(history), 5)

    def test_no_promotion_after_failure(self):
        with self.store.lock():
            with patch.object(self.store, "capture", return_value={"id": "a" * 64}):
                self.assertEqual(service.run(self.store, "backup"), 0)
            with patch.object(self.store, "capture", side_effect=OSError("not to be logged")):
                self.assertEqual(service.run(self.store, "backup"), 1)
            state = vault.read_json(self.store.base / "state.json")
            self.assertEqual(state["backup"]["state"], "failed")
            self.assertEqual(state["backup"]["success"]["id"], "a" * 64)
            self.assertNotIn("not to be logged", str(state))

    def test_preflight_reserve(self):
        with patch.object(vault.shutil, "disk_usage") as usage:
            usage.return_value.free = 12 * vault.GIB
            with self.assertRaises(vault.Failure):
                vault.preflight(self.home, 1)

    def test_missing_key_never_rotated(self):
        with patch.object(vault, "KEYS", self.home / "private"):
            with self.assertRaises(vault.Failure):
                vault.identity()
            key = vault.identity(create=True)
            self.assertEqual(key, vault.identity())
            digest = site.payload.sha256(key)
            with self.assertRaises(vault.Failure):
                vault.identity(create=True)
            self.assertEqual(site.payload.sha256(key), digest)
            key.rename(self.home / "elsewhere")
            with self.assertRaises(vault.Failure):
                vault.identity()
            self.assertFalse(key.exists())

    def test_portable_round_trip_and_damage(self):
        with patch.object(vault, "KEYS", self.home / "id"):
            key = vault.identity(create=True)
        with patch.object(vault, "KEYS", self.home / "other"):
            wrong = vault.identity(create=True)
        cipher = self.home / "site.tar.age"
        portable.seal(self.seed, key, cipher)
        self.assertNotIn(b"isolated-original-data", cipher.read_bytes())
        target = self.home / "parts"
        records = portable.split(cipher, target, 10000)
        self.assertGreater(len(records), 1)
        copy = self.home / "copy.age"
        self.assertEqual(portable.join(target, records, copy), site.payload.sha256(cipher))
        portable.extract(copy, key, self.home / "readback", self.sha)
        self.assertEqual(self.proof.read_bytes(), (self.home / "readback/jobs/proof.txt").read_bytes())
        with self.assertRaises(vault.Failure):
            portable.join(target, records[::-1], self.home / "reordered")
        broken = self.home / "invalid"
        broken.mkdir()
        with self.assertRaises(vault.Failure):
            portable.extract(copy, wrong, broken / "test", self.sha)
        surplus = target / "site.tar.age.99999"
        surplus.write_bytes(b"unexpected")
        with self.assertRaises(vault.Failure):
            portable.join(target, records, self.home / "surplus")
        surplus.unlink()
        last = target / records[-1]["name"]
        last.write_bytes(bytes(len(last.read_bytes())))
        with self.assertRaises(vault.Failure):
            portable.join(target, records, self.home / "corrupt")
        last.unlink()
        with self.assertRaises(vault.Failure):
            portable.join(target, records, self.home / "missing")

    def test_relative_receipt_preserves_access_controls(self):
        # 覆盖说明书给出的相对路径。传链接或放宽权限时不能因此绕过原校验。
        with patch.object(vault, "KEYS", self.home / "id"):
            key = vault.identity(create=True)
            cipher = self.home / "site.tar.age"
            portable.seal(self.seed, key, cipher)
            records = portable.split(cipher, self.home / "parts", 10000)
            receipt = self.home / "local.json"
            vault.write_json(receipt, {"archive_sha256": site.payload.sha256(cipher),
                                       "manifest_sha256": self.sha, "parts": records})
            with contextlib.chdir(self.home):
                portable.verify(self.store, Path("parts"), Path("local.json"), False)
                Path("link.json").symlink_to(receipt)
                with self.assertRaises(vault.Failure):
                    portable.verify(self.store, Path("parts"), Path("link.json"), False)
                receipt.chmod(0o644)
                with self.assertRaises(vault.Failure):
                    portable.verify(self.store, Path("parts"), Path("local.json"), False)

    def test_portable_blocks_unsafe_paths(self):
        example = self.home / "unsafe.tar"
        with portable.tarfile.open(example, "w") as f:
            f.addfile(portable.tarfile.TarInfo("../escape"))
        with patch.object(vault, "KEYS", self.home / "id"):
            key = vault.identity(create=True)
        recipient = subprocess.check_output([vault.executable("age-keygen"), "-y", key]).strip()
        output = self.home / "malformed.age"
        subprocess.run([vault.executable("age"), "-r", recipient.decode(), "-o", output, example],
                       check=True, stderr=subprocess.DEVNULL)
        with self.assertRaises(vault.Failure):
            portable.extract(output, key, self.home / "result", self.sha)
        self.assertFalse((self.home / "escape").exists())

    def test_wrong_seed_and_busy_lock(self):
        with self.store.lock():
            with self.assertRaises(vault.Failure), self.store.lock():
                self.fail("不应重入")
            with self.assertRaises(vault.Failure):
                self.store.initialize(self.seed, "0" * 64)
        self.assertFalse(self.store.password.exists())

    def test_patrol_persists_alert_and_never_follows_links(self):
        initial = vault.patrol.live()
        self.assertEqual(initial, vault.patrol.frozen(self.seed))
        self.proof.rename(self.proof.parent / "missing.txt")
        new = vault.patrol.live()
        self.assertEqual(len(new["issues"]), len(initial["issues"]))
        diff = vault.patrol.compare(new, initial, initial)
        self.assertEqual((len(diff["new"]), len(diff["no_longer_missing"])), (1, 1))
        self.assertEqual(len(vault.patrol.compare(new, initial, new)["outside_baseline"]), 1)
        self.proof.symlink_to(self.seed / "manifest.json")
        self.assertEqual(vault.patrol.live()["issues"][0][3], "unsafe")

    def test_patrol_readonly_when_active(self):
        with contextlib.closing(sqlite3.connect(site.backup.DB_PATH)) as db, db:
            db.execute("UPDATE job SET status='running'")
        with self.assertRaises(RuntimeError):
            vault.patrol.live()
        with self.assertRaises(RuntimeError):
            site.create()


if __name__ == "__main__":
    unittest.main()
