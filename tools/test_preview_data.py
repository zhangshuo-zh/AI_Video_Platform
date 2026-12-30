"""使用一次性目录和独立解释器，确保测试与宿主的 config 及数据库互不影响。"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SEED = """
import sys
from pathlib import Path
sys.path[:0] = ["tools", "app/backend"]
import preview_data, db
from security import verify_password
if sys.argv[3]:
    preview_data.MAX_COPY_BYTES = int(sys.argv[3])
if sys.argv[4]:
    from types import SimpleNamespace
    preview_data.shutil.disk_usage = lambda path: SimpleNamespace(free=int(sys.argv[4]))
name, password = preview_data.prepare(sys.argv[1], Path(sys.argv[2]) if sys.argv[2] else None)
with db.get_conn() as conn:
    user, = conn.execute("SELECT * FROM app_user")
    assert user["username"] == name == "preview"
    assert user["is_superuser"] and not user["must_change_password"]
    assert verify_password(password, user["password_hash"])
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
"""


class PreviewDataTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def seed(self, folder: str, mode: str, source: Path | None = None, *, fail: str = "",
             limit: int | None = None, free: int | None = None) -> Path:
        root = self.root / folder
        target = root / "platform.db"
        env = {"PATH": os.environ["PATH"], "FASTVIDEO_DB": str(target),
               "FASTVIDEO_WORKSPACE": str(root / "workspace"), "FASTVIDEO_FILES": str(root / "files")}
        result = subprocess.run([sys.executable, "-IB", "-c", SEED, mode, str(source or ""),
                                 "" if limit is None else str(limit), "" if free is None else str(free)],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout, "")
        if fail:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(fail, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return target

    def test_empty_is_new_and_cannot_overwrite(self) -> None:
        target = self.seed("empty", "empty")
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM project").fetchone()[0], 0)
        before = target.read_bytes()
        self.seed("empty", "demo", fail="FileExistsError")
        self.assertEqual(target.read_bytes(), before)

    def test_snapshot_rebuilds_only_referenced_business_data(self) -> None:
        source = self.seed("source", "demo")
        with closing(sqlite3.connect(source)) as demo:
            self.assertEqual(demo.execute("SELECT status,provider_code FROM job").fetchall(),
                             [("cancelled", "mock")])
        image_dir = source.parent / "files/1"
        image_dir.mkdir(parents=True)
        buf = BytesIO()
        Image.new("RGB", (3, 2), "blue").save(buf, "PNG")
        data = buf.getvalue()
        (image_dir / "photo.png").write_bytes(data + b"private-path")
        (image_dir / "fake.png").write_bytes(data[:8] + b"private-path")
        (image_dir / "wrong.jpg").write_bytes(data)
        (image_dir / "unrelated.png").write_bytes(data)
        (image_dir / "alias.png").symlink_to("unrelated.png")
        (image_dir / "other.png").hardlink_to(image_dir / "unrelated.png")
        (image_dir / "wrong.png").write_bytes(b"plain text")
        (source.parent / "files/2").symlink_to(image_dir)
        (source.parent / "workspace/.git").mkdir()
        (source.parent / "workspace/.git/config").write_text("private fixture")
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""
                UPDATE app_user SET username='author', password_hash='fixture-original-hash';
                INSERT INTO session(token_hash,user_id,expires_at) VALUES('fixture-session',1,'2099');
                INSERT INTO runtime_path(env_name,path) VALUES('FASTVIDEO_MFLUX_BIN','/unwanted');
                INSERT INTO job(capability,kind,execution_mode,provider_code,model_code)
                    VALUES('image','image','local','mock','mock');
                UPDATE asset SET ref_images='["1/photo.png","1/alias.png","1/other.png","1/wrong.png",
                    "1/../1/photo.png","/absolute.png","1/missing.png","1/fake.png","1/wrong.jpg"]' WHERE id=1;
                UPDATE asset SET ref_images='["2/photo.png"]' WHERE id=2;
                UPDATE audio_clip SET status='queued',job_id=1,path='/private/sound';
                UPDATE shot SET first_frame_image='/unwanted';
                INSERT INTO asset(kind,name) VALUES('scene','未引用的全局场景');
            """)
        before = {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
        target = self.seed("copy", "snapshot", source)
        self.assertEqual(before, {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()})
        with closing(sqlite3.connect(target)) as db:
            for table in ("session", "runtime_path", "job", "secret_value", "project_member"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT name,owner_id FROM project").fetchone(), ("雾港来信", 1))
            self.assertEqual(db.execute("SELECT project_id,episode_id FROM user_context").fetchone(), (1, 1))
            self.assertEqual(db.execute("SELECT DISTINCT first_frame_image FROM shot").fetchall(), [("",)])
            self.assertEqual(db.execute("SELECT status,job_id,path FROM audio_clip").fetchone(), ("draft", None, None))
            images = [json.loads(r[0]) for r in db.execute("SELECT ref_images FROM asset ORDER BY id")]
            self.assertEqual([len(v) for v in images], [1, 0, 0])
            self.assertNotEqual(images[0][0], "1/photo.png")
            media = target.parent / "files"
            self.assertEqual([p for p in media.rglob("*") if p.is_file()], [media / images[0][0]])
            self.assertEqual((media / images[0][0]).read_bytes(), data)
            workspace = target.parent / "workspace"
            self.assertFalse((workspace / ".git").exists())
            docs = db.execute("SELECT rel_path FROM document").fetchall()
            self.assertEqual(len(docs), 2)
            self.assertTrue(all("阿遥" in (workspace / row[0]).read_text() for row in docs))
        self.assertNotIn(b"fixture-original-hash", target.read_bytes())

    def test_snapshot_budget_and_reused_images_are_per_instance(self) -> None:
        source = self.seed("source", "demo")
        frames = source.parent / "files/shots/1"
        frames.mkdir(parents=True)
        frame = frames / "sample.png"
        Image.new("RGB", (8, 8), "red").save(frame, "PNG")
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""
                UPDATE shot SET first_frame_image='shots/1/sample.png',last_frame_image='shots/1/sample.png';
            """)
        total = frame.stat().st_size + sum(p.stat().st_size for p in source.parent.rglob("*.md"))
        self.seed("too-large", "snapshot", source, limit=total - 1, fail="总量超过上限")
        paths = []
        for folder in ("one", "two"):
            target = self.seed(folder, "snapshot", source, limit=total)
            with closing(sqlite3.connect(target)) as db:
                (first, last), = db.execute("SELECT DISTINCT first_frame_image,last_frame_image FROM shot")
            self.assertEqual(first, last)
            self.assertEqual([target.parent / "files" / first], list(target.parent.rglob("*.png")))
            paths.append(first)
        self.assertNotEqual(paths[0], paths[1])

    def test_reserved_disk_space_and_database_headroom(self) -> None:
        source = self.seed("source", "demo")
        floor = 5 * 1024**3
        target = self.seed("low", "snapshot", source, free=floor, fail="磁盘余量不足")
        self.assertFalse(target.exists())
        self.seed("tight", "snapshot", source, free=floor + 64 * 1024**2 + 4096, fail="磁盘余量不足")
        self.seed("enough", "snapshot", source, free=floor + 80 * 1024**2)

    def test_reject_live_alias_and_overlapping_locations(self) -> None:
        source = self.seed("source", "empty")
        alias = self.root / "alias.db"
        alias.symlink_to(source)
        self.seed("alias", "snapshot", alias, fail="离线数据库")
        self.seed("source/inside", "snapshot", source, fail="源快照")
        Path(str(source) + "-wal").write_bytes(b"pending")
        self.seed("copy", "snapshot", source, fail="离线快照")
        self.assertFalse((self.root / "copy").exists())


if __name__ == "__main__":
    unittest.main()
