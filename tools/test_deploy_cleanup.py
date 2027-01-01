"""Offline disposable Git tests for the installed post-deployment library."""

import json
import os
from pathlib import Path
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_cleanup as cleanup


@unittest.skipUnless(sys.platform == "darwin", "macOS 本机发布工具")
class Fixture(unittest.TestCase):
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
        (self.root / ".gitignore").write_text("cache/\n__pycache__/\n*.pyc\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.branch = "feat/synthetic"
        path = self.path = t / "任务/feat--synthetic"
        self.git("worktree", "add", "-qb", self.branch, str(path), "main")
        (path / "new").write_text("new")
        self.source = path / "app/backend/sample.py"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("raise RuntimeError('do not import')\n")
        self.script = path / "tools/probe.py"
        self.script.parent.mkdir()
        self.script.write_text("def answer(): return 42\n")
        self.git("add", "new", "app", "tools", cwd=path)
        self.git("commit", "-qm", "ready", cwd=path)
        self.head = self.remote = self.git("rev-parse", "HEAD", cwd=path)
        self.git("merge", "--ff-only", self.head)
        self.git("update-ref", "refs/remotes/origin/main", self.head)
        self.meta = meta = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path))
        self.key = "includeIf.gitdir:" + str(meta) + ".path"
        (meta / "avp-guard.inc").touch()
        self.git("config", "--local", "--add", self.key, str(meta / "avp-guard.inc"))
        key = {"tree": self.git("rev-parse", "HEAD^{tree}"), "base": self.base,
               "python": str(Path(sys.executable).resolve())}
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
            SUITE=dict(PY=Path(sys.executable)),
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
        self.caches = self.before_publish()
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

    def before_publish(self):
        return []

    def reject(self):
        with self.assertRaises(
            (ValueError, OSError, RuntimeError, subprocess.CalledProcessError)
        ):
            self.task.finish(self.base)
        self.assertTrue(self.path.is_dir())
        self.assertTrue((self.t / "registration.json").exists())
        self.git("show-ref", "--verify", "refs/heads/" + self.branch)


class Retirement(Fixture):
    def test_legacy_receipt_still_requires_clean_tree(self):
        path = self.task.folder / "receipt.json"
        data = cleanup.private(path)
        del data["bytecode"]
        self.dump(path, data)
        self.proof.touch()  # 旧版登记同样必须早于本机复验。
        cache = Path(py_compile.compile(str(self.source), doraise=True))
        self.reject()
        self.assertTrue(cache.is_file())
        cache.unlink()
        cache.parent.rmdir()
        self.task.finish(self.base)
        self.assertFalse(self.path.exists())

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


class BytecodeRetirement(Fixture):
    def before_publish(self):
        return [Path(py_compile.compile(str(src), doraise=True,
                     invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP))
                for src in (self.source, self.script)]

    def test_real_caches_removed_only_with_published_task(self):
        other = self.t / "任务/fix--other"
        self.git("worktree", "add", "-qb", "fix/other", str(other), "HEAD")
        untouched = other / "tools/__pycache__"
        untouched.mkdir()
        keep = untouched / self.caches[1].name
        keep.write_bytes(self.caches[1].read_bytes())
        original = keep.read_bytes()
        total = sum(f.stat().st_size for f in self.caches)
        self.task.finish(self.base)
        result = json.loads((self.task.folder / "result.json").read_text())
        self.assertEqual((result["bytecode_files"], result["bytecode_bytes"]), (2, total))
        self.assertFalse(self.path.exists())
        self.assertNotIn(self.branch, self.git("branch", "--list"))
        self.assertEqual(keep.read_bytes(), original)
        self.git("bundle", "verify", str(self.task.folder / "recovery.bundle"))

    def test_blockers_keep_every_cache(self):
        target = self.caches[0]
        old = target.read_bytes()
        for name in ("KEEP", ".keep", "memo.txt", "other.pyc", "orphan.cpython-312.pyc"):
            extra = target.with_name(name)
            extra.write_bytes(old)
            self.reject()
            self.assertEqual(extra.read_bytes(), old)
            extra.unlink()
        self.owner = "session-B"
        self.reject()
        self.owner = "session-A"
        with target.open():
            self.reject()
        self.assertEqual(target.read_bytes(), old)
        target.write_bytes(old + b"private")
        self.reject()
        self.assertTrue(target.read_bytes().endswith(b"private"))

    def test_preexisting_forgery_and_orphan_never_accepted(self):
        target = self.caches[0]
        buf = target.read_bytes()
        # Even if these contents had already been inventoried, they cannot be reproduced.
        for name, content in ((target.name, buf[:16] + bytes(len(buf) - 16)),
                              (target.name, buf + b"notes"),
                              (target.name.replace("sample.", "absent."), buf)):
            fake = target.with_name(name)
            fake.write_bytes(content)
            inventory = cleanup.cache_inventory(self.path, self.task.status(self.path))
            reason = "逐字节复现" if fake == target else "缓存无对应"
            with self.assertRaisesRegex(cleanup.Hold, reason):
                self.task.inspected(self.path, self.branch, self.meta, inventory,
                                    cleanup.private(self.meta / "avp-tested.json"))
            self.assertEqual(fake.read_bytes(), content)
            if fake != target:
                fake.unlink()
            target.write_bytes(buf)

    def test_interpreter_drift_and_duplicate_tags(self):
        self.flow["SUITE"]["PY"] = self.source
        with self.assertRaisesRegex(cleanup.Hold, "验收解释器"):
            self.task.finish(self.base)
        self.flow["SUITE"]["PY"] = Path(sys.executable)
        shutil.copyfile(self.caches[0], self.caches[0].with_name("sample.cpython-999.pyc"))
        inventory = cleanup.cache_inventory(self.path, self.task.status(self.path))
        with self.assertRaisesRegex(cleanup.Hold, "同一源码"):
            cleanup.exact(self.path, self.git("ls-tree", "-rz", self.head), inventory)

    def test_single_path_attribute_batch_and_extra_metadata(self):
        # 两个目录和 127 个缓存节点，最后一批只有一个路径。
        for n in range(125):
            shutil.copyfile(self.caches[0], self.caches[0].with_name(f"mod{n}.cpython-312.pyc"))
        rows = self.task.status(self.path)
        self.assertEqual(len(cleanup.cache_inventory(self.path, rows)), 127)
        subprocess.run(["/usr/bin/xattr", "-w", "org.example.note", "keep", self.caches[1]],
                       check=True)
        with self.assertRaisesRegex(cleanup.Hold, "附加数据"):
            cleanup.cache_inventory(self.path, rows)
        self.reject()

    def test_links_and_late_replacement(self):
        target = self.caches[1]
        external = self.t / "outside"
        target.rename(external)
        old = external.read_bytes()
        for link in (lambda: target.symlink_to(external), lambda: os.link(external, target)):
            link()
            self.reject()
            target.unlink()
        self.assertEqual(external.read_bytes(), old)
        target.write_bytes(old)
        self.reject()

    def test_drift_after_move_rolls_back(self):
        def late(*args, **kwargs):
            result = self.git(*args, **kwargs)
            if args[:2] == ("worktree", "move") and args[2] == str(self.path):
                (Path(args[3]) / self.caches[0].relative_to(self.path)).write_bytes(b"keep")
            return result

        with patch.object(self.task, "git", late):
            self.reject()
        self.assertEqual(self.caches[0].read_bytes(), b"keep")

    def test_late_ignored_file_survives(self):
        original = cleanup.verify_bytecode
        rel = self.caches[0].relative_to(self.path).with_name("notes.bin")

        def late(*args):
            original(*args)
            moved = self.task.folder / "checkout"
            if moved.exists():
                (moved / rel).write_bytes(b"private")

        with patch.object(cleanup, "verify_bytecode", late):
            self.reject()
        self.assertEqual((self.path / rel).read_bytes(), b"private")


class FailedInventory(Fixture):
    def before_publish(self):
        self.link = self.source.parent / "__pycache__/sample.cpython-312.pyc"
        self.link.parent.mkdir()
        self.link.symlink_to(self.source)

    def test_bad_cache_never_loses_publisher_or_gets_retried(self):
        receipt = cleanup.private(self.task.folder / "receipt.json")
        self.assertEqual(receipt["registration"]["owner"], "session-A")
        self.assertIsNone(receipt["bytecode"])
        self.reject()
        self.assertTrue(self.link.is_symlink())
        self.link.unlink()
        self.link.parent.rmdir()
        self.reject()


if __name__ == "__main__":
    unittest.main()
