"""Offline fixtures only. No real evidence, production services, or database required."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_index as index


class EvidenceIndex(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.out = self.base / ".out"
        self.deliverables = self.base / "deliverables"
        for directory in (self.out, self.deliverables):
            directory.mkdir(mode=0o700)
        self.report = self.base / "before.json"

    def run_cli(self, *args, reject=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            if reject:
                with self.assertRaises(SystemExit) as error:
                    index.main(list(map(str, args)))
                self.assertEqual(error.exception.code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("private-token", stderr.getvalue())
                return
            index.main(list(map(str, args)))
        return json.loads(stdout.getvalue()) if stdout.getvalue() else None

    def test_complete_inventory_groups_equal_content_and_provenance(self):
        task = self.out / "批次"
        task.mkdir()
        (task / "empty").mkdir()
        payload = b"private-token".ljust(1024**2, b"!")
        (task / "image").write_bytes(payload)
        (self.deliverables / "other").write_bytes(b"x" * len(payload))
        (self.deliverables / "copy").write_bytes(payload)
        for directory in [task, self.deliverables]:
            (directory / "tiny").write_bytes(b"same")
        report = self.run_cli(self.deliverables, self.out, "--source", ".out/批次=" + "a" * 40)
        self.assertEqual(report["summary"], {
            "files": 5, "logical_bytes": len(payload) * 3 + 8, "directories": 2,
            "skipped": 0, "duplicate_groups": 1, "review": 0,
        })
        self.assertEqual(report["duplicates"][0]["paths"], [".out/批次/image", "deliverables/copy"])
        entries = {e["path"]: e for e in report["entries"]}
        self.assertEqual(entries[".out/批次/image"]["task"], "批次")
        self.assertEqual(entries[".out/批次/image"]["commit"], "a" * 40)
        self.assertEqual(entries["deliverables/copy"]["commit"], "未知")
        self.assertEqual(entries["deliverables/copy"]["task"], "未知")
        self.assertNotIn("private-token", json.dumps(report))
        self.assertNotIn(str(self.base), json.dumps(report))
        other = self.run_cli(self.out, self.deliverables, "--large-mib", 2)
        self.assertEqual(other["tree_sha256"], report["tree_sha256"])
        self.assertEqual(other["duplicates"], [])

    def test_review_thresholds_never_override_keep_reports_models_or_media(self):
        now = 1_800_000_000_000_000_000
        fixtures = [
            (self.out, "29.log", 29, "保留"),
            (self.out, "30.log", 30, "建议人工复核"),
            (self.deliverables, "89.log", 89, "保留"),
            (self.deliverables, "90.log", 90, "建议人工复核"),
            (self.out, "pinned/KEEP", 105, "KEEP"),
            (self.out, "pinned/deep/a.log", 105, "KEEP"),
            (self.out, "models/misc", 130, "长期保留"),
            (self.out, "报告.log", 130, "长期保留"),
            (self.deliverables, "a.safetensors", 130, "长期保留"),
            (self.deliverables, "final/asset", 130, "长期保留"),
            (self.deliverables, "record.md", 130, "长期保留"),
            (self.deliverables, "video.mp4", 130, "长期保留"),
        ]
        for root, name, days, _ in fixtures:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("preserved")
            stamp = now - days * 86_400_000_000_000
            os.utime(file, ns=(stamp, stamp))
        with patch.object(index.time, "time_ns", return_value=now):
            report = self.run_cli(self.out, self.deliverables)
        entries = {e["path"]: e for e in report["entries"]}
        self.assertEqual(report["summary"]["review"], 2)
        for root, name, _, expected in fixtures:
            self.assertEqual(entries[f"{root.name}/{name}"]["retention"], expected)
            self.assertEqual((root / name).read_text(), "preserved")

    def test_skips_links_and_fifo_without_reading_or_exposing_targets(self):
        outside = self.base / "private-token"
        outside.mkdir()
        (outside / "private-token").write_text("private-token")
        (self.out / "dir").symlink_to(outside)
        (self.out / "file").symlink_to(outside / "private-token")
        (self.out / "cycle").symlink_to(self.out)
        os.mkfifo(self.out / "pipe")
        report = self.run_cli(self.out)
        self.assertEqual(report["summary"]["skipped"], 4)
        self.assertEqual(report["summary"]["files"], 0)
        self.assertNotIn("private-token", json.dumps(report))
        alias = self.base / "alias"
        alias.symlink_to(self.base)
        self.run_cli(alias / ".out", reject=True)
        (outside / ".out").symlink_to(self.out)
        self.run_cli(outside / ".out", reject=True)
        self.run_cli(self.out, "--output", alias / "new.json", reject=True)
        self.assertFalse((self.base / "new.json").exists())

    def test_rejects_swap_between_stat_and_open(self):
        entry = self.out / "item"
        entry.write_text("hello")
        real_digest = index.file_digest

        def swapped(parent, name, expected):
            entry.rename(self.base / "other")
            entry.symlink_to(self.base / "other")
            return real_digest(parent, name, expected)

        with patch.object(index, "file_digest", side_effect=swapped):
            self.run_cli(self.out, "--output", self.report, reject=True)
        self.assertFalse(self.report.exists())

    def test_private_output_no_overwrite_or_write_within_scanned_root(self):
        self.run_cli(self.out, "--output", self.report)
        self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)
        original = self.report.read_bytes()
        self.run_cli(self.out, "--output", self.report, reject=True)
        self.assertEqual(self.report.read_bytes(), original)
        public = self.base / "public"
        public.mkdir()
        public.chmod(0o755)
        for directory in [public, self.out]:
            destination = directory / "index.json"
            self.run_cli(self.out, "--output", destination, reject=True)
            self.assertFalse(destination.exists())
        link = self.base / "link"
        link.symlink_to(self.report)
        self.run_cli(self.out, "--previous", link, reject=True)
        self.run_cli(self.out, "--output", link, reject=True)
        self.assertEqual(self.report.read_bytes(), original)

    def test_diff_rejects_changed_scope_and_inconsistent_baseline(self):
        (self.out / "a").write_bytes(b"abc")
        (self.out / "b").write_bytes(b"abc")
        self.run_cli(self.out, "--output", self.report)
        (self.out / "a").write_bytes(b"xyz")
        (self.out / "b").rename(self.out / "c")
        diff = self.run_cli(self.out, "--previous", self.report)["comparison"]
        self.assertEqual(diff["added"], [".out/c"])
        self.assertEqual(diff["missing"], [".out/b"])
        self.assertEqual(diff["changed"], [".out/a"])
        self.run_cli(self.deliverables, "--previous", self.report, reject=True)
        old = json.loads(self.report.read_text())
        old["entries"][0]["sha256"] = "bad"
        self.report.write_text(json.dumps(old))
        self.run_cli(self.out, "--previous", self.report, reject=True)
        self.report.write_text("private-token")
        self.run_cli(self.out, "--previous", self.report, reject=True)

    def test_invalid_scope_threshold_and_explicit_sources(self):
        self.run_cli(self.base, reject=True)
        self.run_cli(self.out, self.out, reject=True)
        self.run_cli(self.out, "--large-mib", 0, reject=True)
        self.run_cli(self.out, "--source", ".out/absent=" + "a" * 40, reject=True)
        self.run_cli(self.out, "--source", ".out/task=1234", reject=True)


if __name__ == "__main__":
    unittest.main()
