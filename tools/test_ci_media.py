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

    def test_restore_plan_uses_exact_variant_epoch_and_architecture(self):
        names = [
            "libcodec2-1.2_1.2.0-4_amd64v3.deb",
            "ffmpeg_7%3a8.0.1-3ubuntu2_amd64v3.deb",
            "libva2_2.23.0-1ubuntu1.1_amd64.deb",
            "fonts-noto-cjk_1%3a20240730+repack1-1build1_all.deb",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "archives"
            dest.mkdir()
            rows = []
            metadata = []
            for i, name in enumerate(names):
                content = f"package-{i}".encode()
                (cache / name).write_bytes(content)
                package, version, arch = name.removesuffix(".deb").split("_")
                metadata.append(
                    f"Package: {package}\nVersion: {version.replace('%3a', ':')}\n"
                    f"Architecture: {arch.removesuffix('v3')}\nSHA256: {hashlib.sha256(content).hexdigest()}"
                )
                rows.append(
                    f"'https://host/pkg' {name} {len(content)} SHA256:{hashlib.sha256(content).hexdigest()}"
                )
            (cache / names[0].replace("amd64v3", "amd64")).write_bytes(b"package-0")
            (cache / "unknown.deb").write_bytes(b"unknown")
            # 同一个包可能出现在多个镜像记录中，只恢复一次。
            with patch.object(media, "output", return_value="\n\n".join(metadata)):
                self.assertEqual(
                    media.restore(cache, dest, "\n".join([*rows, rows[0]])), len(names)
                )
            self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted(names))
            for name in names:
                self.assertEqual((dest / name).read_bytes(), (cache / name).read_bytes())

    @patch.object(media, "output", return_value="")
    def test_reject_corruption_wrong_size_weak_hash_and_conflicting_rows(self, _query):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "archives"
            dest.mkdir()
            name = "test_1%3a2.3_amd64v3.deb"
            source = cache / name
            source.write_bytes(b"good")
            digest = hashlib.sha256(b"good").hexdigest()
            row = f"'https://host/pkg' {name} 4 SHA256:{digest}"
            bad = row.replace(digest, "0" * 64)
            for plan in (
                bad,
                row.replace(" 4 ", " 3 "),
                row.replace(" 4 ", " 268435457 "),
                row.replace("SHA256:", "MD5Sum:"),
                row[:-1],
                row.split(" SHA256")[0],
                row.replace(name, "../" + name),
                row.replace("amd64v3", "amd64"),
                row + "\n" + bad + "\n" + row,
                bad + "\n" + row,
                row + "\n" + row[:-1],
                row + "\n" + row.replace(" 4 ", " 3 "),
            ):
                with self.subTest(plan=plan):
                    self.assertEqual(media.restore(cache, dest, plan), 0)
                    self.assertFalse(list(dest.iterdir()))
            source.write_bytes(b"oops")
            self.assertEqual(media.restore(cache, dest, row), 0)
            source.unlink()
            (cache / "other.deb").write_bytes(b"good")
            source.symlink_to(cache / "other.deb")
            self.assertEqual(media.restore(cache, dest, row), 0)
            self.assertFalse(list(dest.iterdir()))

    @patch.dict(os.environ, ENV)
    def test_install_reads_current_plan_and_never_trusts_cached_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cache, archives = root / "cache", root / "archives"
            cache.mkdir()
            archives.mkdir()
            name = "libcodec2-1.2_1.2.0-4_amd64v3.deb"
            (cache / name).write_bytes(b"good")
            (cache / "SHA256SUMS").write_text("untrusted")
            plan = f"'https://host/pkg' {name} 4 SHA256:{hashlib.sha256(b'good').hexdigest()}"
            with (
                patch.object(media.tempfile, "mkdtemp", return_value=str(archives)),
                patch.object(media, "retry_download") as download,
                patch.object(media, "output", return_value=plan) as query,
                patch.object(media.subprocess, "run") as install,
            ):
                media.install(["ffmpeg"], cache)
            self.assertEqual(query.call_count, 1)
            self.assertIn("--print-uris", query.call_args.args)
            self.assertIn("Acquire::ForceHash=SHA256", query.call_args.args)
            self.assertEqual((archives / name).read_bytes(), b"good")
            self.assertEqual(download.call_count, 2)
            self.assertIn("--download-only", download.call_args.args)
            self.assertNotIn("Acquire::ForceHash=SHA256", download.call_args.args)
            install.assert_called_once()
            self.assertIn("--no-download", install.call_args.args[0])

    @patch.dict(os.environ, {**ENV, "GITHUB_JOB": "backend"})
    def test_backend_replaces_corrupt_fallback_only_after_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cache = root / "cache"
            cache.mkdir()
            name = "ffmpeg_7%3a8.0.1-3ubuntu2_amd64v3.deb"
            (cache / name).write_bytes(b"oops")
            plan = f"'https://host/pkg' {name} 4 SHA256:{hashlib.sha256(b'good').hexdigest()}"
            archived = root / "archives"
            archived.mkdir()
            mkdtemp = tempfile.mkdtemp

            def temp(*args, **kwargs):
                if kwargs.get("prefix") == "apt-media-":
                    return str(archived)
                return mkdtemp(*args, **kwargs)

            def download(*args, seconds):
                if "--download-only" in args:
                    self.assertFalse((archived / name).exists())
                    self.assertEqual((cache / name).read_bytes(), b"oops")
                    (archived / name).write_bytes(b"good")

            with (
                patch.object(media.tempfile, "mkdtemp", side_effect=temp),
                patch.object(media, "output", return_value=plan),
                patch.object(media, "retry_download", side_effect=download),
                patch.object(media.subprocess, "run") as install,
            ):
                media.install(["ffmpeg"], cache)
            self.assertEqual((cache / name).read_bytes(), b"good")
            install.assert_called_once()

    @patch.dict(os.environ, ENV)
    def test_plan_failure_or_partial_copy_falls_back_to_apt(self):
        for failure in ("query", "copy"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cache, archives = root / "cache", root / "archives"
                cache.mkdir()
                archives.mkdir()
                name = "ffmpeg_1_amd64v3.deb"
                (cache / name).write_bytes(b"good")
                plan = f"'https://host/pkg' {name} 4 SHA256:{hashlib.sha256(b'good').hexdigest()}"
                error = subprocess.TimeoutExpired("apt-get", 45) if failure == "query" else None
                with (
                    patch.object(media.tempfile, "mkdtemp", return_value=str(archives)),
                    patch.object(media, "output", return_value=plan, side_effect=error),
                    patch.object(media.shutil, "copyfileobj", side_effect=OSError) as copy,
                    patch.object(media, "retry_download") as download,
                    patch.object(media.subprocess, "run") as install,
                ):
                    media.install(["ffmpeg"], cache)
                self.assertEqual(copy.call_count, int(failure == "copy"))
                self.assertFalse(list(archives.glob("*.deb")))
                self.assertEqual((cache / name).read_bytes(), b"good")
                self.assertEqual(download.call_count, 2)
                self.assertIn("--download-only", download.call_args.args)
                install.assert_called_once()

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
