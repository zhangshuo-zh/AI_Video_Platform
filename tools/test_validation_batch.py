"""End-to-end batch tests with local Git, disposable tasks and no network."""

from argparse import Namespace
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

command = runpy.run_path(str(Path(__file__).with_name("validation_batch.py")))[
    "command"
]


class Handoff(unittest.TestCase):
    def git(self, *args, cwd=None):
        return subprocess.check_output(
            ["git", *args],
            env=self.env,
            cwd=cwd or self.root,
            text=True,
            stderr=subprocess.PIPE,
        ).rstrip("\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(
            PATH="/opt/homebrew/bin:/usr/bin:/bin",
            HOME=str(self.root),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
        )
        self.git("init", "-qb", "main")
        self.git("config", "core.hooksPath", str(self.root / "hooks"))
        (self.root / "base").write_text("old\n")
        (self.root / ".gitignore").write_text("*.cache\n")
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "base",
        )
        self.base = self.git("rev-parse", "HEAD")
        self.tasks = self.root / "tasks"
        for key in "abc":
            self.git(
                "worktree", "add", "-qb", "feat/" + key, str(self.path(key)), self.base
            )
        self.calls = []
        self.version = 1

        def write(p, d):
            p.write_text(json.dumps(d))
            p.chmod(0o600)

        self.flow = dict(
            ROOT=self.root,
            TASKS=self.tasks,
            HOOKS=self.root / "hooks",
            GIT="git",
            ENV=self.env,
            git=self.git,
            latest=lambda _: self.base,
            code_key=lambda t, b: dict(tree=t, base=b, version=self.version),
            topic=lambda v: self.assertIn(v, ("feat/a", "feat/b")),
            oid=lambda x: self.assertEqual(len(x), 40),
            safe_paths=lambda names: None,
            write_json=write,
            RELEASE=dict(STATE=self.root / "state"),
            SUITE=dict(
                FOCUS_GROUPS=("docs", "static"),
                focus=lambda p, t, g: self.calls.append(g) or "passed",
            ),
        )

    def path(self, k):
        return self.tasks / ("feat--" + k)

    def invoke(self, k, act="handoff", ids=(), apply=False, fresh=False):
        p = self.path(k)
        meta = Path(self.git("rev-parse", "--absolute-git-dir", cwd=p))
        self.flow["context"] = lambda: (p, "feat/" + k, meta)
        out = io.StringIO()
        with redirect_stdout(out):
            command(
                self.flow,
                act,
                Namespace(groups=["docs"], fresh=fresh, ids=ids, apply=apply),
            )
        self.assertFalse((meta / "avp-tested.json").exists())
        if act == "handoff":
            return out.getvalue().split("交接编号 ")[1].split()[0]

    def stage(self, k, name):
        p = self.path(k)
        (p / name).write_bytes((k + "\n").encode())
        self.git("add", "-f", name, cwd=p)
        return self.invoke(k)

    def pair(self):
        return [self.stage("a", "base"), self.stage("b", "中文 稿件")]

    def test_combine_and_isolate(self):
        ids = self.pair()
        before = [self.git("write-tree", cwd=self.path(k)) for k in "ab"]
        self.invoke("c", "batch", ids)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.path("c")), "")
        self.invoke("c", "batch", ids, True)
        self.assertEqual((self.path("c") / "base").read_text(), "a\n")
        self.assertEqual((self.path("c") / "中文 稿件").read_text(), "b\n")
        self.assertEqual(
            before, [self.git("write-tree", cwd=self.path(k)) for k in "ab"]
        )
        self.assertEqual((self.root / "base").read_text(), "old\n")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.path("c")), self.base)

    def test_cache_boundaries(self):
        self.stage("a", "note")
        self.invoke("a", "focus")
        self.assertEqual(self.calls, ["docs"])
        self.invoke("a", "focus", fresh=True)
        self.version += 1
        self.invoke("a", "focus")
        self.stage("a", "more")
        self.assertEqual(len(self.calls), 4)

    def test_index_changed_during_refresh(self):
        ids = self.pair()
        calls = []

        def latest(remote):
            calls.append(remote)
            if len(calls) == 2:
                (self.path("c") / "extra").write_text("new")
                self.git("add", "extra", cwd=self.path("c"))
            return self.base

        self.flow["latest"] = latest
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)
        self.assertEqual((self.path("c") / "base").read_text(), "old\n")

    def test_changed_source(self):
        ids = self.pair()
        (self.path("a") / "base").write_text("later\n")
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)
        self.git("add", "base", cwd=self.path("a"))
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)

    def test_duplicate_and_collision(self):
        ids = [self.stage(k, "base") for k in "ab"]
        for group in (ids, ids[:1] * 2, ["../bad", ids[0]]):
            with self.assertRaises(SystemExit):
                self.invoke("c", "batch", group, True)
        self.assertEqual((self.path("c") / "base").read_text(), "old\n")

    def test_ignored_file_protected(self):
        ids = [self.stage("a", "a.cache"), self.stage("b", "b")]
        extra = self.path("c") / "a.cache"
        extra.write_text("keep")
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)
        self.assertEqual(extra.read_text(), "keep")

    def test_failure_invalidates_previous(self):
        ids = self.pair()
        self.flow["SUITE"]["focus"] = lambda *_: self.fail("probe")
        with self.assertRaises(AssertionError):
            self.invoke("a", "focus", fresh=True)
        with self.assertRaises((OSError, SystemExit)):
            self.invoke("c", "batch", ids, True)

    def test_drift_and_dirty_target(self):
        ids = self.pair()
        self.version += 1
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)
        self.version -= 1
        (self.path("c") / "draft").touch()
        with self.assertRaises(SystemExit):
            self.invoke("c", "batch", ids, True)


if __name__ == "__main__":
    unittest.main()
