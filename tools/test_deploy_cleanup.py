"""Offline disposable Git tests for the installed post-deployment library."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_cleanup as cleanup


@unittest.skipUnless(sys.platform == "darwin", "macOS 本机发布工具")
class Retirement(unittest.TestCase):
    def git(self, *args, cwd=None):
        if args[0] == "ls-remote":
            return self.remote + "\trefs/heads/main"
        return subprocess.check_output(
            ["git", "--no-replace-objects", *args],
            cwd=cwd or self.root,
            env=self.env,
            text=True,
            stderr=subprocess.PIPE,
        ).rstrip("\n")

    def dump(self, path, data):
        path.write_text(json.dumps(data))
        path.chmod(0o600)

    def register(self, path):
        if self.owner != "session-A":
            raise ValueError("其他会话")
        return (
            dict(instance=[str(path), str(self.meta)], branch=self.branch),
            self.git("rev-parse", "HEAD", cwd=path),
            None,
            None,
        )

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/private/tmp", prefix="cleanup-check-")
        self.addCleanup(temp.cleanup)
        t = self.t = Path(temp.name)
        self.env = dict(
            HOME=temp.name,
            PATH="/opt/homebrew/bin:/usr/bin:/bin",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
        )
        self.root = t / "主线"
        self.root.mkdir()
        self.git("init", "-qb", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / "base").write_text("original")
        (self.root / ".gitignore").write_text("cache/\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.branch = "feat/synthetic"
        path = self.path = t / "任务/feat--synthetic"
        self.git("worktree", "add", "-qb", self.branch, str(path), "main")
        (path / "new").write_text("new")
        self.git("add", "new", cwd=path)
        self.git("commit", "-qm", "ready", cwd=path)
        self.head = self.remote = self.git("rev-parse", "HEAD", cwd=path)
        self.git("merge", "--ff-only", self.head)
        self.git("update-ref", "refs/remotes/origin/main", self.head)
        self.meta = meta = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path))
        self.key = "includeIf.gitdir:" + str(meta) + ".path"
        (meta / "avp-guard.inc").touch()
        self.git("config", "--local", "--add", self.key, str(meta / "avp-guard.inc"))
        key = {"tree": self.git("rev-parse", "HEAD^{tree}"), "base": self.base}
        self.dump(meta / "avp-reviewed.json", dict(key=key, head=self.head))
        self.dump(meta / "avp-tested.json", dict(key=key))
        self.owner = "session-A"
        self.dump(t / "registration.json", dict(owner=self.owner))
        lib = t / "share/owner"
        lib.mkdir(parents=True)
        (t / "bin").mkdir()
        (t / "bin/dev-review").touch()
        (lib / "preview_manager.py").touch()
        shutil.copy2(Path(__file__).with_name("deploy_preview.py"), lib)
        state = t / "state"
        (state / "deploy").mkdir(parents=True)
        self.endpoint = ["127.0.0.1", 8000, 100, 101]
        self.flow = dict(
            ROOT=self.root,
            TASKS=path.parent,
            LIB=lib,
            git=self.git,
            RELEASE=dict(
                STATE=state,
                original_ready=lambda: self.git("rev-parse", "HEAD"),
                idle=lambda: tuple(self.endpoint),
            ),
            topic=lambda b: self.assertEqual(b, self.branch),
            oid=lambda v: v,
            write_json=self.dump,
        )
        task = self.task = cleanup.Task(self.flow, self.head)
        task.review.update(
            register=self.register, STATE=t, digest=lambda _: "registration"
        )
        base = t / "preview"
        base.mkdir(mode=0o700)
        task.manager.update(BASE=base, folder=lambda x: x, task_id=lambda *_: "1" * 24)
        self.preview = base / ("1" * 24)
        self.backup = state / "backups/db"
        self.backup.parent.mkdir()
        self.backup.write_text("tested")
        task.remember(path, self.branch, self.base)
        self.proof = state / "deploy/01.json"
        self.dump(
            self.proof,
            dict(
                verified=self.head,
                previous=self.base,
                endpoint=self.endpoint,
                backup=str(self.backup),
            ),
        )

    def reject(self):
        with self.assertRaises(
            (ValueError, OSError, RuntimeError, subprocess.CalledProcessError)
        ):
            self.task.finish(self.base)
        self.assertTrue(self.path.is_dir())
        self.assertTrue((self.t / "registration.json").exists())
        self.git("show-ref", "--verify", "refs/heads/" + self.branch)

    def test_success_and_recovery(self):
        other = self.t / "任务/fix--other"
        self.git("worktree", "add", "-qb", "fix/other", str(other), "HEAD")
        (other / "unpublished").write_text("keep")
        self.task.finish(self.base)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.t / "registration.json").exists())
        self.assertEqual((other / "unpublished").read_text(), "keep")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=other), self.head)
        self.assertNotIn(self.branch, self.git("branch", "--list"))
        self.assertNotIn(
            self.key.lower(), self.git("config", "--local", "--list").lower()
        )
        self.assertTrue((self.task.folder / "result.json").exists())
        bundle = str(self.task.folder / "recovery.bundle")
        self.git(
            "fetch",
            "--no-write-fetch-head",
            bundle,
            "refs/heads/" + self.branch + ":refs/heads/restored",
        )
        self.assertEqual(self.git("rev-parse", "restored"), self.head)

    def test_dirty_and_hidden_changes(self):
        f = self.path / "new"
        f.write_text("not published")
        self.reject()
        self.git("add", "new", cwd=self.path)
        self.reject()
        self.git("restore", "--staged", "new", cwd=self.path)
        self.git("update-index", "--assume-unchanged", "new", cwd=self.path)
        self.reject()
        self.assertEqual(f.read_text(), "not published")

    def test_extra(self):
        for name in ("notes", "cache/local"):
            f = self.path / name
            f.parent.mkdir(exist_ok=True)
            f.write_text("keep")
            self.reject()
            f.unlink()

    def test_parallel_lease(self):
        with cleanup.lock(self.meta / "avp-test.lock"):
            self.reject()
        with (self.path / "new").open():
            self.reject()
        self.git("worktree", "lock", str(self.path))
        self.reject()

    def test_ownership_and_drift(self):
        self.owner = "session-B"
        self.reject()
        self.owner = "session-A"
        self.remote = self.base
        self.reject()
        self.remote = self.head
        self.git("commit", "-qm", "next", "--allow-empty", cwd=self.path)
        self.reject()

    def test_release_proof(self):
        self.endpoint[-1] = 102
        self.reject()
        self.endpoint[-1] = 101
        self.backup.unlink()
        self.reject()
        self.proof.unlink()
        self.reject()

    def test_unknown_preview(self):
        self.preview.mkdir(mode=0o700)
        (self.preview / "KEEP").touch()
        self.reject()
        self.assertTrue((self.preview / "KEEP").exists())

    def test_race(self):
        def late(*args, **kwargs):
            if args[:2] == ("worktree", "remove"):
                (Path(args[2]) / "late").write_text("save me")
            return self.git(*args, **kwargs)

        with patch.object(self.task, "git", late):
            self.reject()
        self.assertEqual((self.path / "late").read_text(), "save me")

    def test_private_ref(self):
        self.git("update-ref", "refs/worktree/preserve", self.base, cwd=self.path)
        self.reject()

    def test_no_receipt(self):
        (self.task.folder / "receipt.json").unlink()
        self.reject()


if __name__ == "__main__":
    unittest.main()
