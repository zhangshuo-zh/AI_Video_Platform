"""本机预览边界。所有文件及端口均取自临时夹具。"""

from importlib import import_module
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

manager = (
    import_module(".preview_manager", __package__)
    if __package__
    else import_module("preview_manager")
)


class ManagerTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.root, self.tasks, self.base = [
            self.temp / k for k in ("Live", "Tasks", "State")
        ]
        for path in (self.root, self.tasks, self.base):
            path.mkdir(mode=0o700)
        replace = patch.object(manager, "BASE", self.base)
        replace.start()
        self.addCleanup(replace.stop)

    def test_snapshots(self):
        def check(f):
            return manager.snapshot_id(f, self.root, self.tasks)

        for path in (self.root, self.tasks, self.base):
            db = path / "copy.db"
            db.touch()
            with self.assertRaises(SystemExit):
                check(db)
            case = self.temp / path.name.lower() / db.name
            if case.exists():
                with self.assertRaises(SystemExit):
                    check(case)
        snap = self.temp / "offline.db"
        snap.touch()
        check(snap)
        link = self.temp / "alias.db"
        link.symlink_to(snap)
        with self.assertRaises(SystemExit):
            check(link)
        link.unlink()
        os.link(snap, link)
        with self.assertRaises(SystemExit):
            check(snap)
        link.unlink()
        before = check(snap)
        snap.write_text("changed")
        self.assertNotEqual(before, check(snap))
        for suffix in ("-wal", "-journal"):
            side = Path(str(snap) + suffix)
            side.write_text("busy")
            with self.assertRaises(SystemExit):
                check(snap)
            side.unlink()

    def test_environment(self):
        with patch.dict(
            os.environ,
            {"GH_TOKEN": "fixture", "FASTVIDEO_DB": "/outside", "API_KEY": "fixture"},
        ):
            env = manager.environment(self.base)
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("API_KEY", env)
        for key in (
            "DB",
            "FILES",
            "WORKSPACE",
            "WORKER_STATE_DIR",
            "JOBS",
            "SHOT_DETAIL_DIR",
        ):
            self.assertEqual(Path(env["FASTVIDEO_" + key]).parent, self.base)
        self.assertEqual(env["FASTVIDEO_AUTO_START_WORKER"], "0")

    def test_control_alias(self):
        target = self.temp / "untouched"
        target.write_text("before")
        path = manager.folder(self.base / "test")
        (path / "stop").symlink_to(target)
        with patch.object(manager, "task_id", return_value="test"):
            with self.assertRaisesRegex(SystemExit, "控制文件"):
                manager.run(
                    self.root, lambda: (self.tasks, "test", path), None, ["clean"]
                )
        self.assertEqual(target.read_text(), "before")

    def test_no_relabel_on_lost_metadata(self):
        path = manager.folder(self.base / "interrupted")
        data = manager.folder(path / "data")
        (data / "platform.db").touch()
        (path / "initialized").write_text("snapshot")
        with patch.object(manager, "task_id", return_value="interrupted"):
            for record in (None, '{"branch":"test","port":8101,"mode":"demo"}'):
                if record:
                    (path / "instance.json").write_text(record)
                with self.assertRaisesRegex(SystemExit, "模式登记"):
                    manager.run(self.root, lambda: (self.tasks, "test", path), None, ["start"])
                self.assertFalse((path / "entry.html").exists())
            manager.run(self.root, lambda: (self.tasks, "test", path), None, ["clean"])
            self.assertFalse(path.exists())

    def test_reservation(self):
        for invalid in (-1, 0, 8000, 9000):
            with self.assertRaises(SystemExit):
                manager.reserve(invalid)
        with manager.reserve(None) as sock:
            host, port = sock.getsockname()
            self.assertEqual(host, "127.0.0.1")
            with self.assertRaises(SystemExit):
                manager.reserve(port)


if __name__ == "__main__":
    unittest.main()
