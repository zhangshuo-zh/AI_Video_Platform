"""验收脚本不能接管现役 Worker，快照必须包含已提交的 WAL 记录。"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from . import _harness as harness, make_release_baseline as baseline
else:
    import _harness as harness
    import make_release_baseline as baseline


class IsolatedChecksTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.live = self.root / "real-worker"
        self.live.mkdir()
        self.dst = self.root / "test" / "test.db"
        self.enterContext(patch.dict(os.environ, FASTVIDEO_AUTO_START_WORKER="1",
                                     FASTVIDEO_WORKER_STATE_DIR=str(self.live)))
        self.enterContext(patch.dict(sys.modules, migrate=Mock(), bootstrap=Mock()))
        self.enterContext(patch.object(sys, "path", sys.path.copy()))

    def assert_isolated(self, env, parent):
        self.assertEqual(env["FASTVIDEO_AUTO_START_WORKER"], "0")
        self.assertEqual(Path(env["FASTVIDEO_WORKER_STATE_DIR"]).parent, parent)
        self.assertNotEqual(Path(env["FASTVIDEO_WORKER_STATE_DIR"]), self.live)

    def test_release_probe_does_not_inherit_worker_or_change_parent(self):
        with patch.object(baseline, "run", return_value="{}") as launch:
            baseline.probe_app()
        env = launch.call_args.kwargs["env"]
        self.assert_isolated(env, Path(env["FASTVIDEO_DB"]).parent)
        self.assertEqual(os.environ["FASTVIDEO_WORKER_STATE_DIR"], str(self.live))
        self.assertEqual(os.environ["FASTVIDEO_AUTO_START_WORKER"], "1")

    def test_empty_browser_db_overrides_inherited_worker_before_migration(self):
        sys.modules["migrate"].migrate.side_effect = lambda **kw: self.assert_isolated(os.environ, self.dst.parent)
        harness.prepare_backend_db(self.dst, copy_live=False)
        sys.modules["migrate"].migrate.assert_called_once()

    def test_sqlite_snapshot_includes_committed_wal_only(self):
        source = self.root / "live.db"
        with closing(sqlite3.connect(source)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE demo(id INTEGER)")
            writer.execute("INSERT INTO demo VALUES(1)")
            writer.commit()
            writer.execute("INSERT INTO demo VALUES(2)")
            harness.prepare_backend_db(self.dst, snapshot=source)
            with closing(sqlite3.connect(self.dst)) as copy:
                self.assertEqual(copy.execute("SELECT id FROM demo").fetchall(), [(1,)])

    def test_standalone_wal_backup_is_read_only_and_destination_must_be_new(self):
        source = self.root / "单独备份 #1.db"
        with closing(sqlite3.connect(self.root / "original.db")) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE demo(id INTEGER)")
        shutil.copyfile(self.root / "original.db", source)
        before = source.read_bytes()
        harness.prepare_backend_db(self.dst, snapshot=source)
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse(list(self.root.glob(source.name + "-*")))
        with closing(sqlite3.connect(self.dst)) as copy:
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM demo").fetchone(), (0,))
        with self.assertRaises(FileExistsError):
            harness.prepare_backend_db(self.dst, snapshot=source)
        with self.assertRaises(FileNotFoundError):
            harness.prepare_backend_db(self.root / "out.db", snapshot=self.root / "missing.db")


if __name__ == "__main__":
    unittest.main()
