"""只使用临时目录及合成数据验证部署后预览保护，不读取本机实例。"""

from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
from typing import Any
import unittest
from unittest.mock import Mock, patch


helper = runpy.run_path(str(Path(__file__).with_name("deploy_preview.py")))
guard = helper["guard"]
seal = helper["seal"]
module = seal.__globals__


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve() / "previews"
        self.path = self.base / ("a" * 24)
        self.data = self.path / "data"
        self.browser = self.path / "browser"
        self.branch = "feat/preview"
        self.db = self.data / "platform.db"
        self.info: dict[str, Any] = dict(
            branch=self.branch,
            mode="demo",
            label="示例",
            port=8152,
            run="c" * 32,
            token="d" * 43,
        )
        self.manager: dict[str, Any] = dict(
            BASE=self.base,
            busy=Mock(return_value=False),
            ready=Mock(return_value=True),
            stop=Mock(),
        )
        for folder in (self.base, self.path, self.data):
            folder.mkdir(mode=0o700)
        for name in ("lease", "server.log", "stop"):
            (self.path / name).touch()
        self.record()
        self.sql("""
            CREATE TABLE project(id INTEGER PRIMARY KEY, title, last_opened_at);
            INSERT INTO project VALUES(1,'原稿',NULL);
            CREATE TABLE session(token_hash, user_id, created_at, expires_at, last_seen_at);
            CREATE TABLE user_context(user_id, project_id, episode_id, updated_at);
            CREATE TABLE future_column(title);
        """)
        (self.data / "workspace").mkdir()
        self.doc = self.data / "workspace" / "初稿.md"
        self.doc.write_text("示例内容")
        self.idle = Mock()
        patcher = patch.dict(module, {"_idle": self.idle})
        patcher.start()
        self.addCleanup(patcher.stop)

    def sql(self, script):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(script)

    def record(self):
        (self.path / "initialized").write_text(self.info["mode"])
        (self.path / "instance.json").write_text(json.dumps(self.info))

    def checked(self):
        return guard(self.path, self.branch, self.manager)

    def retained(self):
        with self.assertRaises((RuntimeError, OSError, sqlite3.Error, ValueError)):
            with self.checked():
                self.fail("不应允许移除工作树")
        self.assertTrue(self.path.is_dir())
        self.manager["stop"].assert_not_called()

    def test_restart_template_sequence(self):
        self.sql("""
            CREATE TABLE pipeline_template(id INTEGER PRIMARY KEY AUTOINCREMENT, title UNIQUE);
            INSERT INTO pipeline_template(title) VALUES('内置');
        """)
        seal(self.path, self.info)
        self.sql("INSERT OR IGNORE INTO pipeline_template(title) VALUES('内置')")
        with self.checked():
            pass
        self.sql("UPDATE pipeline_template SET title='修改模板'")
        self.retained()

    def test_absent(self):
        missing = self.base / ("f" * 24)
        with guard(missing, self.branch, self.manager) as finish:
            self.assertIsNone(finish())
        self.assertFalse(missing.exists())

    def test_snapshot_and_unsealed(self):
        self.retained()
        self.info["mode"] = "snapshot"
        self.record()
        seal(self.path, self.info)
        self.assertFalse((self.path / module["_SEAL"]).exists())
        self.retained()

    def test_no_reseal(self):
        seal(self.path, self.info)
        self.doc.write_text("修改内容")
        with self.assertRaises(FileExistsError):
            seal(self.path, self.info)
        self.retained()

    def test_empty_preserve_other_task(self):
        self.info["mode"] = "empty"
        self.record()
        seal(self.path, self.info)
        other = self.base / ("f" * 24)
        other.mkdir(mode=0o700)
        with self.checked() as finish:
            self.assertIsNone(finish())
        self.assertFalse(self.path.exists())
        self.assertTrue(other.is_dir())

    def test_protect_user_files_and_control(self):
        seal(self.path, self.info)
        self.manager["busy"].return_value = True
        for file in (
            self.data / "upload",
            self.path / "KEEP",
            self.path / "unknown",
            self.path / "entry.html",
            self.data / "platform.db-wal",
            self.data / "platform.db-shm",
        ):
            with self.subTest(name=file.name):
                file.write_text("unexpected")
                self.retained()
                file.unlink()

    def test_project_edits_and_new_tables(self):
        seal(self.path, self.info)
        self.sql("UPDATE project SET title='修改'")
        self.retained()
        self.sql(
            "UPDATE project SET title='原稿'; INSERT INTO future_column VALUES('改动')"
        )
        self.retained()
        self.sql("DELETE FROM future_column; ALTER TABLE session ADD COLUMN draft")
        self.retained()

    def test_reject_bad_identity(self):
        seal(self.path, self.info)
        for key, value in (
            ("branch", "feat/other"),
            ("port", 8000),
            ("mode", "snapshot"),
            ("label", "其他"),
            ("run", "bad"),
        ):
            with self.subTest(key=key), patch.dict(self.info, {key: value}):
                self.record()
                self.retained()

    def test_links_and_browser_lock(self):
        seal(self.path, self.info)
        self.browser.mkdir(mode=0o700)
        for file in (
            self.browser / "SingletonLock",
            self.browser / "other",
            self.data / "loop",
            self.path / "entry.html",
        ):
            with self.subTest(name=file.name):
                file.symlink_to(self.base)
                self.retained()
                file.unlink()
        os.link(self.doc, self.base / "external")
        self.retained()

    def test_stop_only_confirmed_idle_run(self):
        seal(self.path, self.info)
        self.manager["busy"].return_value = True
        self.manager["ready"].return_value = False
        self.retained()
        self.manager["ready"].return_value = True
        self.idle.side_effect = RuntimeError()
        self.retained()
        self.idle.side_effect = None
        with self.checked() as finish:
            self.manager["stop"].assert_called_once_with(self.path, self.info)
            finish()
        self.assertFalse(self.path.exists())

    def test_locked_lease(self):
        seal(self.path, self.info)
        with (self.path / "lease").open("rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.retained()

    def test_late_change_and_git_failure(self):
        seal(self.path, self.info)
        with self.assertRaisesRegex(RuntimeError, "Git"):
            with self.checked() as finish:
                raise RuntimeError("Git")
        with self.assertRaises(RuntimeError):
            finish()
        with self.checked() as finish:
            self.doc.write_text("并发改稿")
            with self.assertRaises(RuntimeError):
                finish()
        self.assertEqual(self.doc.read_text(), "并发改稿")

    def test_navigation_and_archive(self):
        seal(self.path, self.info)
        self.sql("""
            INSERT INTO session VALUES('login',1,2,3,4);
            INSERT INTO user_context VALUES(1,1,2,3);
            UPDATE project SET last_opened_at='today';
        """)
        self.browser.mkdir(mode=0o700)
        (self.browser / "draft").write_text("草稿")
        with self.checked() as finish:
            retained = finish()
        self.assertEqual((retained / "draft").read_text(), "草稿")
        self.assertEqual(retained.parents[1], self.base.with_name("previews-retired"))
        self.assertFalse(self.path.exists())

    def test_preflight_archive_link(self):
        seal(self.path, self.info)
        self.manager["busy"].return_value = True
        self.base.with_name("previews-retired").symlink_to(self.path)
        self.retained()

    def test_initial_upload_and_unknown_root(self):
        upload = self.data / "files"
        upload.mkdir()
        (upload / "draft").touch()
        with self.assertRaises(RuntimeError):
            seal(self.path, self.info)
        self.retained()

    def test_move_race_restores_injected_file(self):
        seal(self.path, self.info)

        def inject(path, info, lease):
            if path != self.path:
                (path / "data" / "draft").write_text("移动中新增")

        self.idle.side_effect = inject
        with self.checked() as finish:
            with self.assertRaises(RuntimeError):
                finish()
        self.assertEqual((self.data / "draft").read_text(), "移动中新增")

    def test_health_change_before_stop(self):
        seal(self.path, self.info)
        self.manager["busy"].return_value = True
        self.manager["ready"].side_effect = (True, False)
        self.retained()

    def test_lease_and_data_recheck_after_stop(self):
        seal(self.path, self.info)
        self.manager["busy"].return_value = True
        self.manager["stop"].side_effect = lambda *_: self.doc.write_text("停止时提交")
        with self.assertRaises(RuntimeError):
            with self.checked():
                self.fail("不得清理停机时发生变更的实例")
        self.assertEqual(self.doc.read_text(), "停止时提交")

    def test_lsof_rejects_extra_connection_or_process(self):
        files = ["p123", "f4", f"n{self.path}/lease"]
        net = ["p123", "f5", "n127.0.0.1:8152", "TST=LISTEN", "TQR=0", "TQS=0"]
        idle = helper["_idle"]
        for opened, tcp in (
            (files + ["p456"], net),
            (files, net + ["TST=ESTABLISHED"]),
            (files, net + ["TQR=1"]),
            (files, ["p456"] + net[1:]),
        ):
            with patch.dict(module, {"_lsof": Mock(side_effect=[opened, tcp])}):
                with self.assertRaises(RuntimeError):
                    idle(self.path, self.info)
        with patch.dict(module, {"_lsof": Mock(side_effect=[files, net])}):
            idle(self.path, self.info)


if __name__ == "__main__":
    unittest.main()
