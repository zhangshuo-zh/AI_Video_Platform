"""只用独立临时目录验证回收边界和子脚本真实退出状态。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import _harness as harness
else:
    import _harness as harness

fs = harness.managed_storage


class TempRetentionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.root / "isolated"
        self.enterContext(patch.dict(os.environ, FASTVIDEO_CHECK_TMP=str(self.base),
                                     CODEX_THREAD_ID="fixture-session"))
        os.environ.pop("FASTVIDEO_KEEP_TMP", None)
        os.environ.pop("FASTVIDEO_TEST_KEEP_HOURS", None)

    def run_dir(self):
        run = fs.TestRun(base=self.base)
        self.addCleanup(run.file.close)
        return run

    def test_success_and_seven_day_boundary(self):
        clean = self.run_dir()
        clean.finish()
        self.assertFalse(clean.path.exists())
        failed = self.run_dir()
        failed.finish(True)
        self.assertEqual(failed.data["hours"], 168)
        deadline = failed.data["at"] + 7 * 86400
        with patch.object(fs.time, "time", return_value=deadline - 1):
            self.assertEqual(fs.reap(self.base), (0, 0))
        with patch.object(fs.time, "time", return_value=deadline):
            self.assertEqual(fs.reap(self.base, dry_run=True)[0], 1)
            self.assertTrue(failed.path.exists())
            self.assertEqual(fs.reap(self.base)[0], 1)
        self.assertFalse(failed.path.exists())

    def test_crash_active_lock_and_explicit_hours(self):
        os.environ["FASTVIDEO_TEST_KEEP_HOURS"] = "0"
        active = self.run_dir()
        self.assertEqual(fs.reap(self.base)[0], 0)
        active.file.close()  # 模拟进程中断，未执行 finish。
        self.assertEqual(fs.reap(self.base, keep_prefix="fvtest-")[0], 0)
        self.assertEqual(fs.reap(self.base)[0], 1)

    def test_explicit_keep_and_marker(self):
        with patch.dict(os.environ, FASTVIDEO_KEEP_TMP="1"):
            pinned = self.run_dir()
            pinned.finish()
        for name in ("KEEP", "nested/KEEP", "nested/.keep", "nested/KEEP_TMP"):
            marked = self.run_dir()
            marker = marked.path / name
            marker.parent.mkdir(exist_ok=True)
            marker.touch()
            marked.finish()
            self.assertTrue(marker.exists())
        self.assertEqual(fs.reap(self.base)[0], 0)
        self.assertTrue(pinned.path.exists())

    def test_maintenance_rejected_before_run(self):
        folder = self.root / "tools"
        folder.mkdir()
        with patch.object(harness, "ROOT", self.root), patch.object(harness.subprocess, "run") as call:
            for name in ("Backup_portable.py", "backup_service.py", "rotation_preview.py",
                         "archive_catalog.py", "site_recovery.py", "space_budget.py"):
                (folder / name).touch()
                with self.assertRaises(SystemExit):
                    harness._run_check("tools/" + name, ["@scratch"])
            call.assert_not_called()
        self.assertFalse(self.base.exists())

    def test_occupied_after_intent(self):
        run = self.run_dir()
        file = run.path / "report"
        file.write_text("in use")
        handles = []

        def open_late(folder, action, **details):
            if action == "reap-intent":
                handles.append(self.enterContext(file.open()))

        with patch.object(fs, "audit", side_effect=open_late):
            run.finish()
        self.assertEqual(len(handles), 1)
        self.assertEqual(file.read_text(), "in use")

    def test_occupied_then_released(self):
        run = self.run_dir()
        with (run.path / "profile").open("wb"):
            run.finish()
            self.assertEqual(fs.reap(self.base)[0], 0)
            self.assertTrue(run.path.exists())
        self.assertEqual(fs.reap(self.base)[0], 1)

    def test_other_session_legacy_and_malformed_records(self):
        os.environ["FASTVIDEO_TEST_KEEP_HOURS"] = "0"
        with patch.dict(os.environ, CODEX_THREAD_ID="other"):
            other = self.run_dir()
            other.finish(True)
        for invalid in ({"owner": "fv-test-v1"}, {"scope": None}, {"hours": False}, []):
            stale = self.run_dir()
            stale.finish(True)
            record = dict(stale.data, **invalid) if isinstance(invalid, dict) else invalid
            stale.record.write_text(json.dumps(record))
            self.assertEqual(fs.reap(self.base)[0], 0)
            self.assertTrue(stale.path.exists())
        self.assertTrue(other.path.exists())

    def test_record_replaced_or_keep_added_during_check(self):
        run = self.run_dir()
        run.record.unlink()
        run.record.write_text("unmanaged")
        run.finish()
        self.assertTrue(run.path.exists())
        self.assertEqual(run.record.read_text(), "unmanaged")
        late = self.run_dir()
        with patch.object(fs, "occupied", side_effect=lambda *a, **kw: (late.path / "KEEP").touch()):
            late.finish()
        self.assertTrue((late.path / "KEEP").exists())

    def test_missing_owner_marker_and_path_traversal(self):
        run = self.run_dir()
        next(run.path.glob(".fv-run-*")).unlink()
        run.finish()
        self.assertTrue(run.path.is_dir())
        self.assertEqual(harness._output_arg("@scratch/inputs", "@scratch", self.base),
                         str(self.base / "inputs"))
        for arg in ("@scratch/..", "@scratch/../other", "@scratch//tmp"):
            with self.assertRaises(ValueError):
                harness._output_arg(arg, "@scratch", self.base)

    def test_foreign_nested_session_is_not_a_child(self):
        parent = self.run_dir()
        with patch.dict(os.environ, CODEX_THREAD_ID="foreign", FASTVIDEO_CHECK_GROUP=parent.data["nonce"]):
            child = fs.TestRun(base=parent.path)
            child.finish(True)
        parent.finish()
        self.assertTrue(child.path.exists())
        self.assertEqual(fs.reap(self.base)[0], 0)

    def test_invalid_child_marker_or_record_blocks_parent(self):
        for damage in ("marker", "record", "truncated"):
            parent = self.run_dir()
            with patch.dict(os.environ, FASTVIDEO_CHECK_GROUP=parent.data["nonce"]):
                child = fs.TestRun(base=parent.path)
                child.finish(True)
            if damage == "marker":
                next(child.path.glob(".fv-run-*")).unlink()
            elif damage == "record":
                child.record.unlink()
            else:
                child.record.write_text(json.dumps({k: child.data[k] for k in ("owner", "scope", "group")}))
            parent.finish()
            self.assertTrue(child.path.exists())

    def test_nested_keep_while_checking_handles(self):
        run = self.run_dir()
        child = run.path / "sub"
        child.mkdir()
        with patch.object(fs, "occupied", side_effect=lambda *a, **kw: (child / "KEEP").touch()):
            run.finish()
        self.assertTrue((child / "KEEP").exists())

    def test_foreign_symlink_and_dry_run_without_registry(self):
        self.base.mkdir()
        foreign = self.base / "fvtest-foreign"
        foreign.mkdir()
        self.assertEqual(fs.reap(self.base, dry_run=True), (0, 0))
        self.assertEqual(list(self.base.iterdir()), [foreign])
        run = self.run_dir()
        run.path.rename(self.base / "original")
        run.path.symlink_to(foreign)
        run.finish()
        self.assertEqual(fs.reap(self.base)[0], 0)
        self.assertTrue(foreign.is_dir())

    def test_archive_survives_success_and_failure(self):
        tools = self.root / "tools"
        tools.mkdir()
        backend = self.root / "app/backend"
        backend.mkdir(parents=True)
        shutil.copy(harness.__file__, tools / "_harness.py")
        shutil.copy(fs.__file__, backend / "managed_storage.py")
        shutil.copy(Path(harness.__file__).with_name("evidence_index.py"), tools)
        (tools / "probe.py").write_text(
            "from pathlib import Path\nimport sys\n"
            "import os, _harness\n"
            "base = Path(os.environ['FASTVIDEO_CHECK_TMP'])\n"
            "assert os.environ['FASTVIDEO_PYTEST_TMPDIR'] == str(base)\n"
            "run = _harness.managed_storage.TestRun('fv-baseline-', base)\n"
            "run.finish()\n"
            "for key in ('MYPY_CACHE_DIR', 'RUFF_CACHE_DIR', 'PYTHONPYCACHEPREFIX'):\n"
            "    path = Path(os.environ[key]); assert base in path.parents\n"
            "    path.mkdir(parents=True, exist_ok=True); (path / 'probe.cache').touch()\n"
            "(Path(sys.argv[1]) / 'temp').write_bytes(b'cache')\n"
            "(Path(sys.argv[2]) / 'report.md').write_bytes(b'report')\n"
            "sys.exit(int(sys.argv[3]))\n"
        )
        old = self.run_dir()
        old.finish(True)
        blocked = subprocess.run(
            [sys.executable, "-B", "tools/_harness.py", "--run", "tools/probe.py",
             "@scratch", "@evidence", "0"], cwd=self.root,
            env=dict(os.environ, FASTVIDEO_EVIDENCE_HOME=str(old.path / "unsafe")),
            capture_output=True, text=True, timeout=30)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertFalse((old.path / "unsafe").exists())
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder).resolve()
            for code in (0, 2):
                result = subprocess.run(
                    [sys.executable, "-B", "tools/_harness.py", "--run", "tools/probe.py",
                     "@scratch", "@evidence", str(code)], cwd=self.root,
                    env=dict(os.environ, FASTVIDEO_EVIDENCE_HOME=str(dest)),
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, code, result.stderr)
            reports = [json.loads(p.read_text()) for p in dest.glob("*/index.json")]
            self.assertEqual(sorted(r["exit_code"] for r in reports), [0, 2])
            self.assertTrue(all(r["summary"]["files"] == 1 for r in reports))
            self.assertEqual([p.read_bytes() for p in dest.rglob("report.md")], [b"report"] * 2)
            self.assertEqual(len(list(self.base.rglob("temp"))), 1)
            self.assertEqual(len(list(self.base.rglob("probe.cache"))), 3)

    def test_browser_exit_codes_and_evidence(self):
        tools = self.root / "tools"
        backend = self.root / "app" / "backend"
        tools.mkdir()
        backend.mkdir(parents=True)
        shutil.copy(harness.__file__, tools / "_harness.py")
        shutil.copy(fs.__file__, backend / "managed_storage.py")
        (tools / "probe.py").write_text(
            "import _harness, os, sys\n"
            "(_harness.temp_dir() / 'evidence').write_text('fixture')\n"
            "if sys.argv[1] == 'exception': raise RuntimeError('failure')\n"
            "if sys.argv[1] == 'abort': os._exit(3)\n"
            "sys.exit(int(sys.argv[1]))\n"
        )

        # 即使调用者漏写 -B，包装器自己的 managed_storage 导入也不能污染源码目录。
        env = dict(os.environ)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env.pop("PYTHONPYCACHEPREFIX", None)

        def invoke(*args):
            return subprocess.run([sys.executable, "tools/_harness.py", *args],
                                  cwd=self.root, env=env, capture_output=True, text=True, timeout=30)

        for arg, code in (("0", 0), ("2", 2), ("exception", 1), ("abort", 3)):
            result = invoke("--run", "tools/probe.py", arg)
            self.assertEqual(result.returncode, code, result.stderr)
            if code == 0:
                self.assertFalse(list(self.base.glob("fv-check-*")), result.stderr)
        self.assertFalse((backend / "__pycache__").exists())
        self.assertFalse((tools / "__pycache__").exists())
        self.assertEqual(len(list(self.base.rglob("evidence"))), 3)
        records = list(self.base.glob(".fv-owned-*/*.run"))
        self.assertEqual(len(records), 3)
        for record in records:
            data = json.loads(record.read_text())
            self.assertEqual(data["hours"], 168)
            record.write_text(json.dumps(dict(data, at=1)))
        self.assertNotEqual(invoke("--prune", "--keep").returncode, 0)
        self.assertEqual(invoke("--prune", "--dry-run").returncode, 0)
        self.assertFalse((backend / "__pycache__").exists())
        self.assertFalse((tools / "__pycache__").exists())
        self.assertEqual(len(list(self.base.rglob("evidence"))), 3)
        self.assertEqual(invoke("--prune").returncode, 0)
        self.assertFalse(list(self.base.glob("fv-check-*")))


if __name__ == "__main__":
    unittest.main()
