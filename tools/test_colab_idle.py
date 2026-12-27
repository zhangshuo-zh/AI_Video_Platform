"""Offline tests. No Google credentials or GPU required."""
import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import colab_batch as client
import colab_idle as vm


class IdleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.end = Mock()
        clock = patch.object(vm.time, "monotonic", return_value=0)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def queue(self, job="a", previous=None, program=""):
        vm.reserve(self.root, job, previous)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as kit:
            kit.writestr("render.py", program)
        data = buf.getvalue()
        (self.root / job / "part0").write_bytes(data)
        vm.submit(self.root, job, hashlib.sha256(data).hexdigest(), 1)

    def tick(self, job="a", **kwargs):
        return vm.step(self.root, job, end=self.end, **kwargs)

    def test_long_render_gets_full_hour_after_exit(self):
        self.queue()
        def long_render(root, job):
            self.clock.return_value = 7200
            with self.assertRaises(RuntimeError):
                self.tick(force=True)
            with self.assertRaises(RuntimeError):
                vm.reserve(root, "b", job)
        self.tick(run=long_render)
        self.clock.return_value = 10799
        self.assertEqual(self.tick(), 1)
        self.end.assert_not_called()
        self.clock.return_value = 10800
        self.assertIsNone(self.tick())
        self.tick()
        self.end.assert_called_once()

    def test_reuse_at_59_minutes_and_stale_stop(self):
        self.queue()
        self.tick(run=Mock())
        self.clock.return_value = 3540
        self.queue("b", "a")
        self.clock.return_value = 3601
        self.assertIsNone(self.tick())
        with self.assertRaises(RuntimeError):
            self.tick(force=True)
        self.tick("b", run=Mock())
        self.clock.return_value += 3599
        self.assertEqual(self.tick("b"), 1)
        self.end.assert_not_called()
        self.clock.return_value += 1
        self.tick("b")
        self.end.assert_called_once()

    def test_early_release_only_idle(self):
        self.queue()
        with self.assertRaises(RuntimeError):
            self.tick(force=True)
        self.tick(run=Mock())
        self.tick(force=True)
        self.end.assert_called_once()

    def test_failed_job_starts_timer(self):
        self.queue()
        self.tick(run=Mock(side_effect=RuntimeError("setup failed")))
        self.assertEqual(vm.read(self.root)["phase"], "idle")
        self.clock.return_value = 3600
        self.tick()
        self.end.assert_called_once()

    def test_bad_upload_and_release_retry(self):
        vm.reserve(self.root, "a", None)
        with self.assertRaises(ValueError):
            vm.submit(self.root, "a", "wrong", 0)
        self.clock.return_value = 3600
        with self.assertRaises(RuntimeError):
            vm.reserve(self.root, "b", "a")
        self.end.side_effect = [OSError(), None]
        with self.assertRaises(OSError):
            self.tick()
        self.tick()
        self.assertEqual(vm.read(self.root)["phase"], "released")

    def test_two_real_processes_isolated_outputs_shared_weights(self):
        program = """from pathlib import Path
cache = Path('models/weight')
Path('result').write_text(cache.read_text() if cache.exists() else 'cold')
cache.write_text('warm')
"""
        self.queue(program=program)
        self.tick()
        self.queue("b", "a", program)
        self.tick("b")
        self.assertEqual((self.root / "a/result").read_text(), "cold")
        self.assertEqual((self.root / "b/result").read_text(), "warm")

    def test_ownership(self):
        def card(endpoint):
            return SimpleNamespace(endpoint=endpoint, accelerator=SimpleNamespace(value="L4"))
        owner = {"server":client.sha(b"mine")}
        self.assertEqual(client.choose([card("mine")], owner).endpoint, "mine")
        for candidates in ([], [card("other")], [card("mine"), card("other")]):
            with self.assertRaises(RuntimeError):
                client.choose(candidates, owner)

    def test_receipts_must_match(self):
        jobs = [{"name":"a"}, {"name":"b"}]
        status = {"finished":True, "errors":{}, "done":jobs}
        self.assertTrue(client.complete(status, jobs))
        for done in ([jobs[0]], [jobs[0]]*2, [{"name":"c"},jobs[0]]):
            self.assertFalse(client.complete(dict(status, done=done), jobs))


if __name__ == "__main__":
    unittest.main()
