"""Lightweight, offline checks. Stub all Git and project subprocesses."""

import io
import runpy
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from threading import Barrier
from unittest.mock import patch


suite = runpy.run_path(str(Path(__file__).with_name("owner_suite.py")))
regression = suite["regression"]
focus = suite["focus"]
TREE = "a" * 40
REPO = Path("/synthetic")
SERIAL = [
    "tools/test_isolated_checks.py",
    "tools/test_navigation_contract.py",
    "tools/test_stage4_trial.py",
    "tools/make_release_baseline.py",
]


class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reads = []
        self.barrier = None
        self.fail = None
        self.summary = "2 passed in 0.1s"
        self.stdout = io.StringIO()
        for ctx in (
            redirect_stdout(self.stdout),
            patch.object(subprocess, "run", self.command),
            patch.object(subprocess, "check_output", self.read),
        ):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)

    def read(self, args, *, cwd, env, text):
        self.reads.append(args[2:])
        if args[2] == "ls-tree":
            return "100644 blob " + TREE + "\ttools/a.py\0"
        self.assertEqual(args[2], "write-tree")
        return TREE

    def command(self, args, *, cwd, env, check, timeout, stdout):
        self.assertTrue(check)
        self.assertEqual(timeout, 2400)
        if args[0] == suite["GIT"]:
            if args[1] == "checkout-index":
                self.assertEqual(cwd, REPO)
                root = Path(args[-1].split("=", 1)[1])
                (root / "tools").mkdir()
                (root / "tools/a.py").touch()
                (root / "app/backend").mkdir(parents=True)
            return
        name = args[2] if args[1] in ("-m", "-IB") else args[1]
        if self.barrier and name in (
            "pip",
            "mypy",
            "tools/doc_structure_check.py",
            "pytest",
        ):
            self.barrier.wait(timeout=5)
        if name == "pytest":
            self.assertEqual(args[1:], ("-m", "pytest", "-q", "-rs", "--tb=short"))
            self.assertEqual(cwd.parts[-2:], ("app", "backend"))
            stdout.write(self.summary)
        if name == SERIAL[-1]:
            self.assertEqual(args[2:4], ("--check", "--pytest-log"))
            self.assertEqual(args[-1].read_text(), self.summary)
        self.calls.append((name, args, cwd, env))
        if name == self.fail:
            raise subprocess.CalledProcessError(17, args)

    def test_parallelism_isolation_and_serial_tail(self):
        self.barrier = Barrier(4)
        self.assertEqual(regression(REPO, TREE), self.summary)
        self.assertEqual(self.reads, [["ls-tree", "-rz", TREE], ["write-tree"]] * 2)
        names = [c[0] for c in self.calls]
        self.assertCountEqual(
            names[:-4],
            ["pip", "ruff", "ruff", "mypy", "tools/doc_structure_check.py", "pytest"],
        )
        self.assertEqual(names[-4:], SERIAL)
        ruff = [c[1] for c in self.calls if c[0] == "ruff"]
        self.assertEqual(ruff[0][-1], ".")
        self.assertEqual(ruff[1][-1].name, "a.py")
        parallel = {
            name: (cwd, env)
            for name, _, cwd, env in self.calls
            if name in ("pip", "mypy", "tools/doc_structure_check.py", "pytest")
        }
        self.assertNotEqual(parallel["pytest"][0], parallel["mypy"][0])
        for key in (
            "HOME",
            "TMPDIR",
            "FASTVIDEO_DB",
            "FASTVIDEO_WORKSPACE",
            "FASTVIDEO_WORKER_STATE_DIR",
            "MYPY_CACHE_DIR",
            "RUFF_CACHE_DIR",
        ):
            self.assertEqual(len({env[key] for _, env in parallel.values()}), 4)
        for _, env in parallel.values():
            self.assertFalse(Path(env["TMPDIR"]).exists())
            self.assertEqual(env["FASTVIDEO_AUTO_START_WORKER"], "0")
        self.assertIn("[regression] 通过，耗时", self.stdout.getvalue())

    def test_failure_blocks_following_steps(self):
        for name in (
            "pip",
            "ruff",
            "mypy",
            "tools/doc_structure_check.py",
            "pytest",
            *SERIAL,
        ):
            with self.subTest(name=name):
                self.calls.clear()
                self.fail = name
                with self.assertRaises(subprocess.CalledProcessError) as caught:
                    regression(REPO, TREE)
                self.assertEqual(caught.exception.returncode, 17)
                tail = SERIAL[: SERIAL.index(name) + 1] if name in SERIAL else []
                self.assertEqual([c[0] for c in self.calls if c[0] in SERIAL], tail)
        self.assertNotIn("[regression] 通过", self.stdout.getvalue())

    def test_empty_pytest_log_fails(self):
        self.summary = ""
        with self.assertRaisesRegex(SystemExit, "pytest"):
            regression(REPO, TREE)
        self.assertNotIn(SERIAL[-1], [c[0] for c in self.calls])

    def test_focus_only_runs_named_commands(self):
        expected = {
            "static": ["pip", "ruff", "ruff", "mypy"],
            "docs": ["tools/doc_structure_check.py"],
            "backend": ["pytest"],
            "preview": [
                f"tools/test_preview_{n}.py" for n in ("manager", "data", "web")
            ],
            "cleanup": ["tools/test_deploy_cleanup.py", "tools/test_deploy_preview.py"],
        }
        self.assertCountEqual(suite["FOCUS_GROUPS"], expected)
        for group, names in expected.items():
            with self.subTest(group=group):
                self.calls.clear()
                self.reads.clear()
                self.assertTrue(focus(REPO, TREE, group))
                self.assertEqual(self.reads, [["ls-tree", "-rz", TREE], ["write-tree"]])
                self.assertCountEqual([c[0] for c in self.calls], names)
                if group == "cleanup":
                    for _, args, _, _ in self.calls:
                        self.assertEqual(args[:2], ("/usr/bin/python3", "-IB"))

    def test_focus_rejects_unknown_group_before_checkout(self):
        for group in ("regression", "baseline", "../docs", "", None):
            with self.assertRaises(SystemExit):
                focus(REPO, TREE, group)
        self.assertEqual(self.reads, [])

    def test_special_modes_and_second_tree_mismatch_stop_before_checks(self):
        for results in (["120000 blob x\tlink\0"], ["", TREE, "", "b" * 40]):
            with patch.object(subprocess, "check_output", side_effect=results):
                with self.assertRaises(SystemExit):
                    regression(REPO, TREE)
                self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
