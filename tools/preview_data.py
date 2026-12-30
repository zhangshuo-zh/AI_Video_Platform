"""隔离预览的初始数据。仅在新进程配置好预览目录后、导入 main 前运行。"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path

USERNAME = "preview"
MAX_COPY_BYTES = 1024**3
# 与平台备份一样为日志等留出额外空间。数据库还需同时容纳 WAL 与检查点。
_DB_MARGIN = 64 * 1024**2
_MAX_SOURCE_PIXELS = 40_000_000


def _demo(owner: int, conn: sqlite3.Connection) -> None:
    from config import WORKSPACE_DIR
    from repositories.audio import clips
    from repositories.content import assets, episodes, shots
    from repositories.documents import documents
    from repositories.projects import projects

    pid = projects.create("雾港来信", "退潮后，邮差收到一封来自明天的信。", ["悬疑", "短片"], owner)["id"]
    eid = episodes.create(pid, "第一集 · 潮线")["id"]
    girl = assets.create(pid, "character", "阿遥", "海岛邮差", "短发，橘色雨衣，斜背邮包")["id"]
    pier = assets.create(pid, "scene", "东岸旧码头", "晨雾中的木栈桥", "灰蓝海面，远景灯塔")["id"]
    letter = assets.create(pid, "prop", "蓝色信封", "邮戳日期是明天", "靛蓝色信封，白色邮戳")["id"]
    shots.create(eid, "雾笛声里，栈桥渐渐显出轮廓。", "海雾退散，灯塔的光掠过湿木板。",
                 5, [pier], shot_size="远景", camera_move="推", aspect="16:9")
    sid = shots.create(eid, "阿遥俯身捡起信封。", "橘色雨衣的邮差从栈桥上拾起蓝色信封。",
                       4, [girl, pier, letter], shot_size="中景", aspect="16:9")["id"]
    shots.create(eid, "信封上的邮戳还没干。", "水滴滑过信封上的日期。",
                 3, [letter], shot_size="特写", aspect="16:9")
    clips.create(project_id=pid, episode_id=eid, shot_id=sid, kind="dialogue",
                 speaker="阿遥", text="可是，明天的船还没有开啊。", created_by=owner)
    # 只写已结束的演示历史，不提交作业，也不启动执行器。
    conn.execute(
        """INSERT INTO job(project_id,episode_id,shot_id,capability,kind,execution_mode,
           provider_code,model_code,prompt_snapshot,status,created_by)
           VALUES(?,?,?,'video','video_local','local','mock','mock-1',?,'cancelled',?)""",
        (pid, eid, sid, "演示记录 · 栈桥上的蓝色信封", owner),
    )
    for kind, body in (
        ("novel", "天刚亮，阿遥在退潮的栈桥上捡到一封蓝色的信。邮戳上写的是明天。"),
        ("script", "外景 · 东岸旧码头 · 清晨\n\n雾笛声响。阿遥拾起蓝色信封，盯着邮戳。\n\n阿遥：可是，明天的船还没有开啊。"),
    ):
        rel = f"p{pid}/{kind}/潮线.md"
        (WORKSPACE_DIR / rel).parent.mkdir(parents=True, exist_ok=True)
        (WORKSPACE_DIR / rel).write_text(body + "\n", encoding="utf-8")
        documents.create(pid, eid, kind, "潮线", rel, None)


# 只投影创作字段。由预览库生成账号、权限、日期、作业状态等。
_FIELDS = {
    "project": "id name description status art_style genre_style style_notes commercial_mode delivery_mode",
    "project_tag": "project_id tag",
    "episode": "id project_id seq title status",
    "shot": ("id episode_id seq summary prompt duration asset_ids variant_ids shot_size camera_move "
             "aspect style negative_prompt trim_in_ms trim_out_ms transition first_frame_image last_frame_image"),
    "asset": "id project_id kind name aliases summary consistency_prompt consistency_prompt_en ref_images",
    "asset_tag": "asset_id tag",
    "asset_character_profile": "asset_id biography personality growth_arc text_prompt",
    "asset_variant": "id asset_id variant_type name prompt ref_images sort_order",
    "audio_clip": "id project_id episode_id shot_id kind speaker text notes",
    "document": "id project_id episode_id kind title rel_path status summary outro",
}


def _read(root: Path, relative: str, limit: int) -> bytes | None:
    """逐级以目录句柄打开，拒绝软链接、硬链接、设备及超限文件。"""
    parts = relative.split("/")
    if any(not s or s.startswith(".") or "\\" in s or "\0" in s for s in parts):
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        with ExitStack() as stack:
            parent = os.open(root, flags | os.O_DIRECTORY)
            stack.callback(os.close, parent)
            for part in parts[:-1]:
                parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
                stack.callback(os.close, parent)
            fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                    return None
                data = stream.read(limit + 1)
                return data if len(data) == info.st_size else None
    except OSError:
        return None


def _available(directory: Path) -> int:
    from config import DISK_MIN_FREE_GB

    remaining = shutil.disk_usage(directory).free - DISK_MIN_FREE_GB * 1024**3 - _DB_MARGIN
    if remaining <= 0:
        raise ValueError("磁盘余量不足，已停止预览导入")
    return remaining


def _clean_image(data: bytes, ext: str) -> bytes | None:
    """只导入可完整解码的单帧图。重编码去掉附带的原始路径、EXIF 和尾随内容。"""
    from PIL import Image, ImageOps
    from imagetypes import MAX_IMAGE_BYTES

    fmt = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[ext]
    try:
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            if image.width * image.height > _MAX_SOURCE_PIXELS or getattr(image, "n_frames", 1) != 1:
                return None
            image.load()
            ImageOps.exif_transpose(image, in_place=True)
            alpha = "A" in image.getbands() or "transparency" in image.info
            with image.convert("RGBA" if alpha else "RGB") as clean, BytesIO() as out:
                clean.info.clear()
                clean.save(out, format=fmt, quality=95)
                return out.getvalue() if out.tell() <= MAX_IMAGE_BYTES else None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


class _Payload:
    """每次导入独立记账，素材多处引用共用本次预览的同一副本。"""

    def __init__(self, root: Path, db: sqlite3.Connection):
        from config import DB_PATH

        self.root = root
        self.db = db
        self.database_dir = DB_PATH.parent
        self.page_size = db.execute("PRAGMA page_size").fetchone()[0]
        self.images: dict[str, str] = {}
        self.copied = 0
        self.check()

    def check(self, pending: int = 0) -> None:
        # 同一卷上除了写入的素材，保守预留新库及同等大小的 WAL。
        available = _available(self.database_dir) - pending
        pages = available // (2 * self.page_size)
        if pages < self.db.execute("PRAGMA page_count").fetchone()[0]:
            raise ValueError("磁盘余量不足，已停止预览导入")
        self.db.execute(f"PRAGMA max_page_count={pages}").fetchone()

    def write(self, target: Path, data: bytes) -> None:
        if self.copied + len(data) > MAX_COPY_BYTES:
            raise ValueError("预览素材与文稿总量超过上限")
        target.parent.mkdir(parents=True, exist_ok=True)
        if _available(target.parent) < len(data):
            raise ValueError("磁盘余量不足，已停止预览导入")
        self.check(len(data))
        with target.open("xb") as output:
            output.write(data)
        self.copied += len(data)

    def image(self, folder: str, name: str) -> str:
        from config import FILES_DIR
        from imagetypes import MAX_IMAGE_BYTES, sniff

        if not isinstance(name, str) or not re.fullmatch(
            re.escape(folder) + r"/[a-zA-Z0-9_-]{1,128}\.(?:png|jpe?g|webp)", name
        ):
            return ""
        if name in self.images:
            return self.images[name]
        self.images[name] = ""
        data = _read(self.root / "files", name, MAX_IMAGE_BYTES)
        if not data or not (ext := sniff(data[:12])) or ext != Path(name).suffix[1:].replace("jpeg", "jpg"):
            return ""
        if not (clean := _clean_image(data, ext)):
            return ""
        dest = f"{folder}/{secrets.token_hex(16)}.{ext}"
        self.write(FILES_DIR / dest, clean)
        self.images[name] = dest
        return dest


def _document(payload: _Payload, row: dict) -> bool:
    from config import DOC_MAX_BYTES, WORKSPACE_DIR

    folder = f"p{row['project_id']}/{row['kind']}"
    if row["kind"] not in ("novel", "script") or not re.fullmatch(
        re.escape(folder) + r"/[^/]+\.md", row["rel_path"]
    ):
        return False
    data = _read(payload.root / "workspace", row["rel_path"], DOC_MAX_BYTES)
    if data is None:
        return False
    try:
        if b"\0" in data:
            return False
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    rel = f"{folder}/{row['id']}.md"
    payload.write(WORKSPACE_DIR / rel, data)
    row["rel_path"] = rel
    return True


def _snapshot(source: Path, dest: sqlite3.Connection, owner: int) -> None:
    payload = _Payload(source.parent, dest)
    projects: dict[int, int] = {}
    references: set[int] = set()
    assets: set[int] = set()
    # 不挂载源库到可写连接。immutable 禁止创建或更新源目录中的 WAL / SHM。
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as src:
        src.execute("PRAGMA trusted_schema=OFF")
        tables = {r[1] for r in src.execute("PRAGMA main.table_list") if r[2] == "table"}
        if not {"project", "episode", "shot", "asset", "schema_version"} <= tables:
            raise ValueError("请指定平台的离线数据库备份")
        for table, fields in _FIELDS.items():
            if table not in tables:
                continue
            # 表名、列名均来自常量，排除视图和生成列。
            available = {r[1] for r in src.execute(f"PRAGMA main.table_xinfo({table})") if r[6] == 0}
            names = [field for field in fields.split() if field in available]
            rows = src.execute(f"SELECT {','.join(names)} FROM main.{table}")
            for index, record in enumerate(rows):
                if index % 256 == 0:
                    payload.check()
                row = dict(zip(names, record))
                if any((key == "id" or key.endswith("_id")) and value is not None
                       and (type(value) is not int or value <= 0) for key, value in row.items()):
                    raise ValueError("快照中的记录编号异常")
                if table == "project":
                    row["owner_id"] = owner
                elif table == "episode":
                    projects[row["id"]] = row["project_id"]
                elif table == "shot":
                    for field in ("asset_ids", "variant_ids"):
                        ids = json.loads(row.get(field, "[]"))
                        if not isinstance(ids, list) or any(type(i) is not int or i <= 0 for i in ids):
                            raise ValueError("快照中的分镜引用异常")
                        if field == "asset_ids":
                            references.update(ids)
                    for key in ("first_frame_image", "last_frame_image"):
                        folder = f"shots/{projects[row['episode_id']]}"
                        row[key] = payload.image(folder, row.get(key, ""))
                elif table == "asset":
                    if row["project_id"] is None and row["id"] not in references:
                        continue
                    assets.add(row["id"])
                elif "asset_id" in row and row["asset_id"] not in assets:
                    continue
                elif table == "document" and not _document(payload, row):
                    continue
                if table in ("asset", "asset_variant"):
                    folder = str(row["id"] if table == "asset" else row["asset_id"])
                    images = json.loads(row.get("ref_images", "[]"))
                    if not isinstance(images, list):
                        raise ValueError("快照中的资产引用异常")
                    row["ref_images"] = json.dumps([
                        ref for name in images if (ref := payload.image(folder, name))
                    ])
                dest.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                             tuple(row.values()))
        payload.check()


def prepare(mode: str, source: Path | None) -> tuple[str, str]:
    """只接受全新目标，返回本次预览的管理员和随机口令，调用者不得记录口令。"""
    import config
    import db
    import migrate
    from repositories.context import context
    from repositories.users import users
    from security import hash_password

    if mode not in ("empty", "demo", "snapshot") or (mode == "snapshot") != (source is not None):
        raise ValueError("预览模式与快照参数不匹配")
    paths = {"FASTVIDEO_DB": config.DB_PATH, "FASTVIDEO_FILES": config.FILES_DIR,
             "FASTVIDEO_WORKSPACE": config.WORKSPACE_DIR}
    if any(os.environ.get(key) != str(path) for key, path in paths.items()):
        raise ValueError("请在独立进程中指定预览数据目录")
    target = config.DB_PATH
    if db.DB_PATH != target or migrate.DB_PATH != target:
        raise ValueError("数据库路径不一致")
    for folder in (config.FILES_DIR, config.WORKSPACE_DIR):
        if folder.is_symlink() or (folder.exists() and any(folder.iterdir())):
            raise ValueError("预览素材和文稿目录必须为空")
    if source is not None:
        if source.is_symlink() or not source.is_file() or source.stat().st_nlink != 1:
            raise ValueError("需要独立的离线数据库文件")
        source = source.resolve()
        # macOS 的 SQLite 即使关闭了最后一个连接，也可能留下空 WAL 和 SHM。
        if any(side.exists() and side.stat().st_size
               for side in (Path(str(source) + "-wal"), Path(str(source) + "-journal"))):
            raise ValueError("请使用已关闭、无旁路日志的离线快照")
        if any(p.resolve().is_relative_to(source.parent) for p in paths.values()):
            raise ValueError("预览目录不得放在源快照内")
    if os.path.lexists(target):
        raise FileExistsError("预览目标已存在")
    if any(os.path.lexists(str(target) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("预览目标已有数据库日志")
    target.parent.mkdir(parents=True, exist_ok=True)
    if source is not None:
        _available(target.parent)
    with target.open("xb"):
        pass
    migrate.migrate(verbose=False)
    password = secrets.token_urlsafe(24)
    with db.transaction() as conn:
        user = users.create(USERNAME, "预览管理员", hash_password(password),
                            is_superuser=True, must_change_password=False, role_codes=["admin"])
        owner = user["id"]
        if mode == "demo":
            _demo(owner, conn)
        elif source is not None:
            _snapshot(source, conn, owner)
        first = conn.execute(
            """SELECT p.id, e.id FROM project p LEFT JOIN episode e ON p.id=e.project_id
               ORDER BY p.status='active' DESC, e.id IS NULL, p.id, e.seq LIMIT 1"""
        ).fetchone()
        if first:
            context.set(owner, project_id=first[0], episode_id=first[1])
    return USERNAME, password
