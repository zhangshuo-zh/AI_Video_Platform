"""媒体依赖探测、超时及缓存回归。仅测试临时文件和模拟命令。"""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ci_media as media

ENV = dict(GITHUB_ACTIONS="true", RUNNER_OS="Linux", RUNNER_TEMP="/tmp", GITHUB_JOB="writing")


class MediaChecks(unittest.TestCase):
    @patch.dict(os.environ, ENV)
    def test_ready_does_not_use_network(self):
        with (
            patch.object(media, "output", return_value=" ... subtitles V->V Render text"),
            patch.object(media.shutil, "which", return_value="/bin/ok"),
            patch.object(media, "install") as install,
        ):
            media.main()
            install.assert_not_called()

    def test_ass_description_does_not_substitute_for_subtitles_filter(self):
        with (
            patch.object(media.shutil, "which", return_value="yes"),
            patch.object(
                media, "output", return_value=" ... ass V->V Render ASS subtitles onto input video"
            ),
        ):
            self.assertEqual(media.missing(False), ["ffmpeg"])

    def test_probe_missing(self):
        with patch.object(media.shutil, "which", return_value=None):
            self.assertEqual(media.missing(False), ["ffmpeg", "fontconfig", "fonts-noto-cjk"])
            self.assertEqual(media.missing(True)[-2:], ["xvfb", "xauth"])
        with (
            patch.object(media.shutil, "which", return_value="yes"),
            patch.object(media, "output", return_value="other"),
        ):
            self.assertEqual(media.missing(False), ["ffmpeg"])

    @patch.dict(os.environ, ENV)
    def test_failed_postcondition(self):
        with (
            patch.object(media, "missing", return_value=["ffmpeg"]),
            patch.object(media, "install") as install,
            self.assertRaises(SystemExit),
        ):
            media.main()
        install.assert_called_once()

    @patch.object(media.time, "sleep")
    def test_bounded_timeout(self, sleep):
        fail = subprocess.CalledProcessError(124, "timeout")
        with patch.object(media.subprocess, "run", side_effect=[fail, None]) as run:
            media.retry_download("update", seconds=60)
            self.assertEqual(run.call_count, 2)
            self.assertIn("60", run.call_args.args[0])
        sleep.assert_called_once()
        with (
            patch.object(media.subprocess, "run", side_effect=fail) as run,
            self.assertRaises(type(fail)),
        ):
            media.retry_download("update", seconds=60)
        self.assertEqual(run.call_count, 2)

    def test_only_valid_planned_file_is_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "archives"
            dest.mkdir()
            name = "test_1%3a2.3_all.deb"
            source = cache / name
            source.write_bytes(b"good")
            (cache / "other.deb").write_bytes(b"unknown")
            plan = f"'https://host/pkg' {name} 4 MD5Sum:ignored\n'x' ../bad.deb 1 any"
            index = (
                "Package: test\nArchitecture: all\nVersion: 1:2.3\nSHA256: "
                + hashlib.sha256(b"good").hexdigest()
            )
            with patch.object(media, "output", return_value=index):
                self.assertEqual(media.restore(cache, dest, plan), 1)
                self.assertEqual([p.name for p in dest.iterdir()], [name])
                (dest / name).unlink()
                source.write_bytes(b"bad")
                self.assertEqual(media.restore(cache, dest, plan), 0)
                self.assertFalse((dest / name).exists())
                source.unlink()
                source.symlink_to(cache / "other.deb")
                self.assertEqual(media.restore(cache, dest, plan), 0)

    @patch.dict(os.environ, ENV)
    def test_no_install_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp)
            with (
                patch.object(media.tempfile, "mkdtemp", return_value=str(sub)),
                patch.object(media, "retry_download") as download,
                patch.object(
                    media.subprocess, "run", side_effect=subprocess.CalledProcessError(100, "apt")
                ) as install,
                self.assertRaises(subprocess.CalledProcessError),
            ):
                media.install(["ffmpeg"], sub / "missing-cache")
            self.assertEqual(download.call_count, 2)
            install.assert_called_once()
            self.assertIn("--no-download", install.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
