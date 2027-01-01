"""验收脚本的运行隔离、快照一致性和发布基线取证。"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import venv
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from . import _harness as harness, make_release_baseline as baseline
else:
    import _harness as harness
    import make_release_baseline as baseline


if __package__:
    from . import space_budget as budget
else:
    import space_budget as budget


class SpaceBudgetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.outside, self.state = base / "app", base / "other", base / "state"
        for k in budget.LIMITS:
            if k != "evidence":
                (self.root / k).mkdir(parents=True)
        (self.root / "app/backend/backup.py").touch()
        self.out = self.root / ".out"

    def record(self, notify=False):
        return budget.record(self.root, self.outside, self.state, notify)

    def test_review_groups_are_advisory_and_keep_nested(self):
        for name in ("old", "pinned", "git", "fresh"):
            group = self.out / name
            group.mkdir()
            child = group / {"pinned": ".KEEP", "git": ".git"}.get(name, "sample")
            child.write_bytes(b"unchanged")
            if name != "fresh":
                os.utime(child, (1, 1))
            os.utime(group, (1, 1))
        row, _ = self.record()
        self.assertEqual(row["maintenance"][".out"]["review_groups"], ["old"])
        self.assertEqual(row["maintenance"][".out"]["protected"], 2)
        self.assertEqual((self.out / "old/sample").read_bytes(), b"unchanged")
        self.assertIn("old", (self.state / "latest.md").read_text())

    def test_archive_separate_integrity(self):
        archive = self.outside.parent / "avp-archives/one"
        archive.mkdir(parents=True)
        payload = archive / "catalog.json.gz"
        payload.write_bytes(b"original")
        marker = archive / "COMPLETE"
        marker.write_text(budget.hashlib.sha256(payload.read_bytes()).hexdigest())
        for p in (payload, marker):
            p.chmod(0o600)
        row, _ = self.record()
        self.assertEqual(row["total"], 0)
        self.assertEqual(row["maintenance"]["archive"]["complete"], 1)
        payload.write_bytes(b"changed")
        self.assertIn("归档清单需复核", self.record()[1])
        marker.unlink()
        marker.symlink_to(payload)
        self.assertEqual(self.record()[0]["maintenance"]["archive"]["incomplete"], 1)

    def test_preview_invalidated_on_new_snapshot_or_failure(self):
        vault = self.root / "app/backend/data/backups/.automatic-v1"
        snaps = vault / "repository/snapshots"
        snaps.mkdir(parents=True)
        a, b = "a" * 64, "b" * 64
        for key in (a, b):
            (snaps / key).touch()
        now = budget.dt.datetime.now(budget.dt.timezone.utc)
        state = {k: {"state": "ok", "success": {"at": now.isoformat(), "id": a}}
                 for k in ("backup", "audit", "drill")}
        budget.atomic_text(vault / "state.json", budget.json.dumps(state))
        self.record()
        report = dict(kept=[a], protected=[a], policy_candidates=[b], review_only=[b])
        budget.save_preview(report, now.date(), self.state)
        row = self.record()[0]
        self.assertIn("1 个待人工复核", row["maintenance"]["preview"])
        self.assertNotIn(a, (self.state / "preview.json").read_text())
        (snaps / ("c" * 64)).touch()
        self.assertIn("重新预演", self.record()[0]["maintenance"]["preview"])
        state["drill"]["state"] = "failed"
        budget.atomic_text(vault / "state.json", budget.json.dumps(state))
        self.assertIn("演练需复核", self.record()[1])
        with self.assertRaises(ValueError):
            budget.save_preview(dict(report, protected=[b]), now.date(), self.state)

    def test_daily_job_stays_read_only_on_invalid_state(self):
        vault = self.root / "app/backend/data/backups/.automatic-v1"
        vault.mkdir()
        target = vault / "state.json"
        target.symlink_to(self.out / "missing")
        with patch.object(budget.subprocess, "run") as call:
            row, warnings = self.record()
            call.assert_not_called()
        self.assertIn("备份状态不可确认", warnings)
        self.assertIsNone(row["maintenance"]["backup"]["snapshots"])
        self.assertTrue(target.is_symlink())
        self.assertFalse((self.out / "missing").exists())

    def test_link_and_inode(self):
        src = self.out / "a"
        src.write_bytes(os.urandom(9000))
        os.link(src, self.out / "b")
        self.outside.mkdir()
        (self.outside / "c").write_bytes(os.urandom(9000))
        (self.out / "external").symlink_to(self.outside)
        row, _ = self.record()
        self.assertEqual(row["total"], src.stat().st_blocks * 512)
        self.assertGreater(row["allocated"]["evidence"], 0)

    def test_missing_category_preserves_history(self):
        self.record()
        file = self.state / "budget.json"
        old = file.read_bytes()
        self.out.rmdir()
        with self.assertRaises(OSError):
            self.record()
        self.assertEqual(old, file.read_bytes())

    def test_private_paths(self):
        self.state.symlink_to(self.out)
        with self.assertRaises(ValueError):
            self.record()
        self.assertFalse(list(self.out.iterdir()))
        self.state.unlink()
        self.state.mkdir(mode=0o700)
        (self.state / "lock").symlink_to(self.out / "x")
        with self.assertRaises(OSError):
            self.record()
        self.assertFalse((self.out / "x").exists())

    def test_reject_link_and_corruption(self):
        self.outside.symlink_to(self.out)
        with self.assertRaises(ValueError):
            self.record()
        self.outside.unlink()
        file = self.state / "budget.json"
        file.write_text("broken")
        with self.assertRaises(ValueError):
            self.record()
        self.assertEqual(file.read_text(), "broken")

    def test_thresholds_and_trend(self):
        row = budget.sample(self.root, self.outside)
        row["free"] = 100 * budget.GB
        row["total"] = 39 * budget.GB
        row["allocated"]["deliverables"] = 25 * budget.GB
        self.assertEqual(len(budget.assess(row, {})), 1)
        day = budget.dt.date.fromisoformat(row["date"])
        days = {str(day - budget.dt.timedelta(days=i)): {"total": (39 - i) * budget.GB}
                for i in range(14)}
        self.assertEqual(len(budget.assess(row, days)), 2)
        row.update(total=40 * budget.GB, free=49 * budget.GB)
        self.assertEqual(len(budget.assess(row, {})), 3)

    def test_same_day_and_notification_retry(self):
        with patch.object(budget, "assess", return_value=["test"]), patch.object(
                budget.subprocess, "run", side_effect=[OSError(), None]) as send:
            for _ in range(3):
                self.record(True)
        self.assertEqual(send.call_count, 2)
        data = budget.json.loads((self.state / "budget.json").read_text())
        self.assertEqual(len(data["history"]), 1)
        self.assertNotIn("notification_failed", data)

    def test_lock(self):
        self.record()
        with (self.state / "lock").open() as lock:
            budget.fcntl.flock(lock, budget.fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.record()


class CheckBytecodeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.backend = self.root / "app/backend"
        self.backend.mkdir(parents=True)
        # 验收套件本身默认禁写。去掉外层保护才能发现子进程漏传。
        self.enterContext(patch.dict(os.environ, {"PATH": os.environ["PATH"]}, clear=True))

    def test_service_frontend_override_and_worker_pass_policy_to_grandchildren(self):
        (self.backend / "config.py").touch()
        (self.backend / "probe.py").write_text(
            "import config, subprocess, sys\n"
            "subprocess.run([sys.executable, '-c', 'import config'], check=True, timeout=10)\n"
        )
        (self.backend / "uvicorn.py").write_text(
            "import config, probe, sys\n"
            "def run(app, host, port, log_level):\n"
            "    print(config.FRONTEND_DIR, app, host, port, log_level)\n"
            "if __name__ == '__main__': print(*sys.argv[1:])\n"
        )
        (self.backend / "worker.py").write_text(
            "import os, probe, sys\n"
            "assert sys.argv[1:] == ['--poll', '0.2']\n"
            "assert os.environ['FASTVIDEO_WORKER_MAX_RUNTIME'] == '5'\n"
        )
        log = self.root / "server.log"
        with log.open("wb") as out:
            for frontend in (None, self.root):
                with harness.start_service(8012, backend=self.backend, frontend=frontend, stdout=out) as child:
                    self.assertEqual(child.wait(timeout=20), 0)
        self.assertEqual(log.read_text().splitlines(), [
            "main:app --host 127.0.0.1 --port 8012 --log-level warning",
            f"{self.root} main:app 127.0.0.1 8012 warning",
        ])
        env = {"FASTVIDEO_WORKER_MAX_RUNTIME": "5"}
        with harness.start_worker(self.backend, env=env) as child:
            self.assertEqual(child.wait(timeout=20), 0)
        self.assertEqual(env, {"FASTVIDEO_WORKER_MAX_RUNTIME": "5"})
        self.assertNotIn("PYTHONDONTWRITEBYTECODE", os.environ)
        self.assertFalse(list(self.root.rglob("__pycache__")))

    def test_explicit_cache_environment_is_kept_without_merging_parent(self):
        for env in ({"PYTHONPYCACHEPREFIX": str(self.root / "cache")}, {"PYTHONDONTWRITEBYTECODE": "yes"}):
            self.assertEqual(harness.check_python_env(env.copy()), env)
        self.assertEqual(harness.check_python_env({"PYTHONDONTWRITEBYTECODE": ""}),
                         {"PYTHONDONTWRITEBYTECODE": "1"})

    def test_worker_runner_restricts_cache_policy_to_a_boolean(self):
        # Worker 到请求脚本还有一层白名单。去掉外层环境，实测下一级 Python 导入。
        (self.root / "probe.py").write_text("ok = True\n")
        env = dict(os.environ, HOME=str(self.root), TMPDIR=str(self.root),
                   FASTVIDEO_DB=str(self.root / "test.db"),
                   FASTVIDEO_TEST_SKIP_ENV="1", **harness.isolated_worker_env(self.root))
        subprocess.run([sys.executable, "-B", "-c", """
import os, subprocess, sys
from types import SimpleNamespace
from worker_pkg.helpers import _child_env
os.environ.update(PYTHONPYCACHEPREFIX="private-path", PYTHONDONTWRITEBYTECODE="private-value",
                  FASTVIDEO_ADMIN_PASSWORD="private-value")
for no_write, prefix in [(True, None), (False, "private-path"), (False, None)]:
    sys.dont_write_bytecode, sys.pycache_prefix = no_write, prefix
    env = _child_env(None)
    assert env == _child_env(SimpleNamespace(pass_env=("PYTHONPYCACHEPREFIX", "PYTHONDONTWRITEBYTECODE")))
    assert "PYTHONPYCACHEPREFIX" not in env and "FASTVIDEO_ADMIN_PASSWORD" not in env
    if no_write or prefix:
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"
        subprocess.run([sys.executable, "-c", "import probe"], cwd=sys.argv[1],
                       env=env, check=True, timeout=10)
    else:
        assert "PYTHONDONTWRITEBYTECODE" not in env
""", str(self.root)], cwd=harness.BACKEND, env=env, check=True, timeout=30)
        self.assertFalse(list(self.root.rglob("*.pyc")))

    def test_browser_reexec_preserves_entry_args_and_case_environment(self):
        tools = self.root / "tools"
        tools.mkdir()
        shutil.copy(harness.__file__, tools)
        (self.backend / "managed_storage.py").touch()
        venv.EnvBuilder(symlinks=True, with_pip=False).create(self.backend / ".venv")
        (tools / "entry.py").write_text(
            "import _harness as h, subprocess, sys\n"
            "switched = sys.executable == str(h.backend_python())\n"
            "sys.modules['pydantic'] = object() if switched else None\n"
            "h.ensure_browser_backend('not-the-entry.py')\n"
            "assert switched and sys.argv[1:] == ['--case', '3'] and sys.dont_write_bytecode\n"
            "subprocess.run([sys.executable, '-c', 'import _harness'], check=True, timeout=10)\n"
        )
        subprocess.run([sys.executable, "-B", "entry.py", "--case", "3"], cwd=tools, check=True, timeout=20)
        self.assertFalse(list(self.root.rglob("__pycache__")))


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

    def test_production_scenarios_never_reuse_another_run(self):
        with patch.dict(sys.modules, _harness=harness):
            if __package__:
                from . import production_scenario_check as scenario
            else:
                import production_scenario_check as scenario
        first = self.root / "run-a"
        second = self.root / "run-b"
        for directory in (first, second):
            directory.mkdir()
        with (patch.object(scenario, "TMP", first, create=True),
              patch.object(harness, "temp_dir", side_effect=[first, second]),
              patch.object(harness, "free_port", side_effect=[41001, 41002])):
            for directory, port in ((first, 41001), (second, 41002)):
                scenario.prepare_env()
                self.assertEqual(scenario.BASE, f"http://127.0.0.1:{port}")
                self.assertEqual(Path(os.environ["FASTVIDEO_DB"]), directory / "platform.db")
                self.assert_isolated(os.environ, directory)
                (directory / "KEEP").write_text(directory.name)
        self.assertEqual((first / "KEEP").read_text(), first.name)
        self.assertEqual(sys.modules["bootstrap"].ensure_admin.call_count, 2)
        with patch.object(harness, "temp_dir", side_effect=AssertionError("成果不能随临时缓存回收")):
            scenario.prepare_env(evidence_parent=first)
            self.assertEqual(scenario.TMP.parent, first.resolve())
            self.assertEqual((first / "KEEP").read_text(), first.name)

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


if __package__:
    from . import archive_catalog as catalog, rotation_preview as rotate
else:
    import archive_catalog as catalog
    import rotation_preview as rotate


class ArchivePolicyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "src"
        self.dest = home / "archive"
        self.media = self.root / "deliverables" / "group"
        self.media.mkdir(parents=True)
        (self.root / ".git").mkdir()
        (self.root / ".out").mkdir()
        (self.media / "report.md").write_text("![sample](a%20b.jpg)")
        self.img = self.media / "a b.jpg"
        self.img.write_bytes(b"sample")
        self.enterContext(patch.object(catalog.subprocess, "check_output", return_value=b""))

        def clone_file(source, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

        self.enterContext(patch.object(catalog, "clone", side_effect=clone_file))

    def build(self):
        catalog.build(self.root, self.dest, True)
        with catalog.gzip.open(self.dest / "catalog.json.gz") as f:
            return catalog.json.load(f)

    def test_reference_and_independent_copy(self):
        index = self.build()
        self.assertTrue(index["files"]["deliverables/group/a b.jpg"]["referenced"])
        catalog.verify(self.root, self.dest)
        (self.dest / "deliverables/group/a b.jpg").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            catalog.verify(self.root, self.dest)
        self.assertEqual(self.img.read_bytes(), b"sample")

    def test_relative_paths_css_and_srcset(self):
        text = """url("../a.png?v=1") <img srcset="a%20b.jpg 1x, a2.jpg 2x">"""
        result = set(catalog.targets("deliverables/group/example.html", text, self.root))
        self.assertEqual(result, {"deliverables/a.png", "deliverables/group/a b.jpg",
                                  "deliverables/group/a2.jpg"})

    def test_explicit_query_redaction(self):
        paths = list(catalog.targets("README.md", ".out/a.png?token=secret", self.root))
        self.assertEqual(paths, [".out/a.png"])

    def test_keep_and_unresolved_are_protected(self):
        (self.media / "KEEP").touch()
        data = self.build()
        self.assertEqual(data["policy"], "retain-all")
        self.assertFalse(any(v["copy"] for v in data["files"].values()))

    def test_broken_link_and_existing_archive(self):
        (self.media / "link").symlink_to(self.dest / "missing")
        self.assertFalse(self.build()["files"]["deliverables/group/link"]["copy"])
        with self.assertRaises(FileExistsError):
            self.build()

    def test_nested_output_rejected(self):
        with self.assertRaises(ValueError):
            catalog.build(self.root, self.root / ".out/new")

    def test_source_changed(self):
        self.build()
        self.img.write_text("changed")
        with self.assertRaises(ValueError):
            catalog.verify(self.root, self.dest)

    def test_catalog_tampering(self):
        self.build()
        (self.dest / "catalog.json.gz").write_bytes(b"x")
        with self.assertRaises(ValueError):
            catalog.verify(self.root, self.dest)


class RotationPolicyTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.digest = "a" * 64, "b" * 64, "c" * 64
        self.state = {key: {"state": "ok", "success": {"id": self.a, "sha256": self.digest}}
                      for key in ("audit", "backup", "drill")}
        self.snaps = [{"id": key, "hostname": "fastvideo", "tags": [rotate.v.TAG, self.digest]}
                      for key in (self.a, self.b)]

    def test_protect_export(self):
        receipt = {"snapshot": self.b, "manifest_sha256": self.digest}
        _, pins = rotate.bindings(self.snaps, self.state, [receipt], None)
        self.assertEqual(pins, {self.a, self.b})
        receipt["manifest_sha256"] = self.b
        with self.assertRaises(rotate.v.Failure):
            rotate.bindings(self.snaps, self.state, [receipt], None)

    def test_local_receipt_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            (base / "drive-x").mkdir()
            rotate.v.write_json(base / "drive-x/local.json", {"n": 1})
            self.assertEqual(rotate.exports(base), [{"n": 1}])
            rotate.v.write_json(base / "drive-x.json", {"n": 2})
            with self.assertRaises(rotate.v.Failure):
                rotate.exports(base)

    def test_missing_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            (base / "drive-unknown").mkdir()
            with self.assertRaises(rotate.v.Failure):
                rotate.exports(base)

    def test_missing_source_receipt_stops_before_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder).resolve()
            base = home / "data/backups/.automatic-v1"
            work = home / "scratch"
            work.mkdir(mode=0o700)
            base.mkdir(mode=0o700, parents=True)
            (base / "repository/locks").mkdir(parents=True)
            (base / "drive-unconfirmed").mkdir()
            (base / "operation.lock").touch(mode=0o600)
            rotate.v.write_json(base / "vault.json", {"format": 1})
            with patch.object(rotate.v, "preflight"), patch.object(rotate.subprocess, "run") as run:
                with self.assertRaises(rotate.v.Failure):
                    rotate.rehearse(base, work)
                run.assert_not_called()
            self.assertFalse(list(work.iterdir()))

    def test_isolated_cli(self):
        result = rotate.subprocess.run([sys.executable, "-IB", rotate.__file__, "--help"],
                                       check=True, capture_output=True)
        self.assertIn(b"scratch", result.stdout)

    def test_stale_success(self):
        self.state["drill"]["state"] = "failed"
        with self.assertRaises(rotate.v.Failure):
            rotate.bindings(self.snaps, self.state, [], None)

    def test_preview_cannot_remove_pin(self):
        vault = Mock()
        vault.run.return_value = rotate.json.dumps([{"keep": [], "remove": self.snaps}])
        report = rotate.propose(vault, {self.a, self.b}, {self.a})
        self.assertEqual(report["review_only"], [self.b])
        self.assertIn("--dry-run", vault.run.call_args.args)
        self.assertNotIn("--prune", vault.run.call_args.args)

    def test_unverified_or_partial_set(self):
        vault = Mock()
        vault.run.return_value = rotate.json.dumps([{"keep": self.snaps, "remove": None}])
        for ids in ({self.a}, {self.a, self.b, self.digest}):
            with self.assertRaises(rotate.v.Failure):
                rotate.propose(vault, ids, {self.a})


class ReleaseEvidenceTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = root / "模拟库 #1.db"
        self.doc = root / "目标机基准.md"
        self.enterContext(patch.dict(os.environ, FASTVIDEO_DB=str(self.db)))
        self.enterContext(patch.object(baseline, "TARGET_BASELINE", self.doc))
        self.table = "\n".join([
            "| # | 档位 | 目标机读数 | 状态 |", "|---|---|---|---|",
            *(f"| {i} | {name} | — | 未跑 |"
              for i, name in enumerate(baseline.TARGET_TRACKS, 1)),
        ])

    def read_table(self, text):
        self.doc.write_text(text, encoding="utf-8")
        return baseline.target_baseline_state()

    def test_only_target_rows_with_completed_readings_count(self):
        text = self.table.replace("未跑", "未跑（权重不在本机）", 1)
        text += "\n\n## 本机对照\n\n| 1 | M4 | 31 秒 | 已跑 |\n"
        self.assertEqual(self.read_table(text), (0, 6))
        text = text.replace("— | 未跑 |", "冷 12.31 s，热 9.52 s | 已跑 |", 1)
        text = text.replace("— | 未跑 |", "0.5 秒 | 待验收 |", 1)
        text = text.replace("— | 未跑 |", "10 s | 未通过（解码失败） |", 1)
        self.assertEqual(self.read_table(text), (1, 6))
        self.assertEqual(self.read_table(self.table.replace("— | 未跑", "0.42秒 | 已跑")), (6, 6))
        self.assertTrue(baseline._target_seconds("首 token 0.3 s，完整回答 4 秒, VL 首 token 0.85s"))

    def test_target_table_must_keep_all_six_unique_tracks(self):
        with self.assertRaisesRegex(SystemExit, "目标机基准"):
            baseline.target_baseline_state()
        for broken in ("", self.table + "\n\n" + self.table, self.table.rpartition("\n")[0],
                       self.table.replace("| 2 |", "| 1 |"), self.table.replace("5B-QAD", "1.3B-QAD"),
                       self.table + "\n| 7 | M4 | 1 s | 已跑 |",
                       self.table.replace("---|", "--|", 1),
                       self.table.replace("未跑 |", "未跑 | 备注 |", 1)):
            with self.subTest(text=broken), self.assertRaisesRegex(SystemExit, "目标机基准"):
                self.read_table(broken)

    def test_invalid_target_evidence_never_silently_approves(self):
        for entry in ("待补 | 未测", "— | 已跑", "31 | 已跑", "0.0 s | 已跑", "-1 s | 已跑",
                      "本机 31 秒 | 已跑", "模拟 31 s | 已跑", "预估 30 s | 已跑",
                      "本地 1 秒 | 已跑", "非目标机 1 秒 | 已跑", "失败 1 秒 | 已跑", "仿真 1 秒 | 已跑",
                      "2 s | 未跑", "待测 | 已跑", "M4 31 秒 | 已跑", "1 秒，热 待测 | 已跑"):
            with self.subTest(entry=entry), self.assertRaisesRegex(SystemExit, "第 1 档"):
                self.read_table(self.table.replace("— | 未跑", entry, 1))

    def test_matrix_keeps_history_and_never_combines_model_variants(self):
        self.assertEqual(baseline.validation_matrix(), [])
        self.assertFalse(self.db.exists())
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE provider_config(capability,backend,provider,model,enabled);
                CREATE TABLE model_validation(id INTEGER PRIMARY KEY,capability,backend,provider,
                                              model,kind,state,job_id,created_at);
                INSERT INTO provider_config VALUES ('video','local','fastmetal','5b',1);
                INSERT INTO model_validation VALUES
                    (1,'video','local','fastmetal','5b','env_check','ok',NULL,''),
                    (2,'video','local','fastmetal','1.3b','real_call','ok',3,''),
                    (3,'video','local','fastmetal','1.3b','artifact_review','ok',3,''),
                    (4,'video','local','fastmetal','1.3b','target_machine','ok',3,'');
            """)
            before = self.db.read_bytes()
            self.assertEqual(baseline.provider_slot_counts(), (1, 1))
            matrix = {s["model"]: s for s in baseline.validation_matrix()}
            self.assertEqual(before, self.db.read_bytes())
            self.assertEqual(set(matrix), {"5b", "1.3b"})
            self.assertTrue(matrix["5b"]["configured"])
            self.assertFalse(matrix["1.3b"]["configured"])
            self.assertEqual(set(matrix["5b"]["kinds"]), {"env_check"})
            self.assertFalse(any(s["production_ready"] for s in matrix.values()))
            db.executescript("""
                INSERT INTO model_validation VALUES
                    (5,'video','local','fastmetal','5b','real_call','ok',9,''),
                    (6,'video','local','fastmetal','5b','artifact_review','ok',9,''),
                    (7,'video','local','fastmetal','5b','target_machine','ok',9,''),
                    (8,'video','local','fastmetal','5b','target_machine','failed',10,'');
            """)
            current = next(s for s in baseline.validation_matrix() if s["configured"])
            self.assertTrue(current["production_ready"])  # 服务端三项条件齐全
            self.assertEqual(current["kinds"]["target_machine"]["job_id"], 10)
            self.assertTrue(self.check_evidence(matrix=[current]))
            current["kinds"]["target_machine"]["state"] = "ok"
            self.assertFalse(self.check_evidence(matrix=[current]))

    def check_evidence(self, matrix=(), count="1/6", row="", done=1, header=None):
        facts = dict(target_done=done, target_total=6, matrix=matrix)
        row = row or "| （现役库无验证记录） | — | — | — | — | — | 否 |"
        if header is None:
            header = ("| 槽位 | 环境检查 | 模拟 | 真实调用 | 目标机基准 | 产物验收 | 生产可用 |\n"
                      "|---|---|---|---|---|---|---|")
        document = (f"## 2. 模型验证矩阵（现役库只读）\n{header}\n{row}"
                    + f"\n> 目标机基准：**{count} 已跑**\n\n## 3. 说明\n"
                    + "> 目标机基准：**1/6 已跑**\n")
        return baseline.check_target_evidence(facts, document)

    def test_ci_checks_stored_counts_and_readiness_even_without_live_db(self):
        self.assertFalse(self.check_evidence(count="0/6", done=0))
        self.assertTrue(self.check_evidence(count="0/6"))
        self.assertTrue(self.check_evidence(count="1/7"))
        ready = "| 视频 · local · fastmetal / 5b | ok | — | ok（#9） | ok（#9） | ok | 是 |"
        self.assertFalse(self.check_evidence(row=ready))
        self.assertTrue(self.check_evidence(row=ready, count="0/6", done=0))
        missing = ready.replace("ok（#9） | ok | 是", "— | ok | 是")
        self.assertTrue(self.check_evidence(row=missing))
        self.assertTrue(self.check_evidence(row=missing.replace(" · local · ", "·local·")))
        self.assertFalse(self.check_evidence(row=missing.replace("local", "cloud")))
        self.assertTrue(self.check_evidence(row=ready.replace("ok | 是", "failed | 是")))

    def test_stored_yes_needs_same_live_model_and_latest_review(self):
        slot = dict(capability="video", backend="local", provider="fastmetal", model="5b",
                    configured=True, enabled=True, production_ready=True,
                    kinds={k: {"state": "ok", "job_id": 7} for k in
                           ("env_check", "real_call", "target_machine", "artifact_review")})
        row = "| " + " | ".join(baseline._matrix_row(slot)) + " |"
        self.assertFalse(self.check_evidence(matrix=[slot], row=row))
        self.assertTrue(self.check_evidence(matrix=[slot], row=row.replace("5b", "1.3b")))
        self.assertTrue(self.check_evidence(matrix=[slot], row=row.replace("#7", "#8")))
        slot["kinds"]["artifact_review"]["state"] = "failed"
        slot["production_ready"] = False
        self.assertTrue(self.check_evidence(matrix=[slot], row=row))

    def test_malformed_matrix_cannot_hide_ready_claims(self):
        row = "| 视频 · local · fastmetal / 5b | ok | — | ok（#9） | ok（#9） | ok | 是 |"
        header = "| 槽位 | 环境检查 | 模拟 | 真实调用 | 目标机基准 | 产物验收 | 生产可用 |"
        for broken in ("", header, header + "\n|---|", header.replace("槽位", "模型") + "\n|" + "---|" * 7):
            with self.subTest(header=broken):
                self.assertTrue(self.check_evidence(row=row, header=broken))
        for broken in (row.replace("是", "**是**"), row[:-1], row[1:], row + "\n" + row,
                       row.replace("| — ", ""), row.replace("| — ", "| 注释 "),
                       row.replace("是", "已通过"), row.replace("是", "否") + "\n" + row):
            with self.subTest(broken=broken):
                self.assertTrue(self.check_evidence(row=broken))


def load_tests(loader, tests, pattern):
    """Keep the retention checks in the existing isolation gate."""
    if __package__:
        from . import test_evidence_index, test_temp_retention
    else:
        import test_evidence_index
        import test_temp_retention
    for module in (test_evidence_index, test_temp_retention):
        tests.addTests(loader.loadTestsFromModule(module))
    return tests


if __name__ == "__main__":
    unittest.main()
