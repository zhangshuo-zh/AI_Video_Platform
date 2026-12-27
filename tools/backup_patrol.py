"""以只读事务巡检业务文件引用。只保存记录键与路径摘要，不抄录稿件或原路径。"""
from __future__ import annotations

from collections import Counter
import hashlib
from pathlib import Path
import stat

if __package__:
    from . import site_recovery as site
else:
    import site_recovery as site


def classify(root: Path, relative: str, digest: str = "") -> str:
    path = Path(relative)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\0" in relative:
        return "unsafe"
    current = root
    try:
        if root.resolve() != root or root.is_symlink():
            return "unsafe"
        for part in path.parts:
            current /= part
            entry = current.lstat()
            if stat.S_ISLNK(entry.st_mode):
                return "unsafe"
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            return "unsafe"
        if digest and site.payload.sha256(current) != digest:
            return "mismatch"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "unreadable"
    return "present"


def scan(db, roots: dict[str, Path]) -> dict:
    counts: dict[str, Counter] = {}
    defects = set()
    paths: dict[str, set] = {}
    imported = dict(db.execute("SELECT rowid,imported_sha256 FROM asset_generation_step"))
    compositions = dict(db.execute("SELECT rowid,sha256 FROM composition"))

    def inspect(kind, folder, key, rel, index=0, digest=""):
        if not rel:
            return
        if not isinstance(rel, str):
            raise ValueError("非文本文件引用")
        rel = rel.replace("\\", "/")
        if folder == "files":
            rel = rel.removeprefix("/api/files/").removeprefix("/files/")
        if kind == "asset_generation_step":
            digest = imported.get(key) or ""
        if kind == "composition":
            digest = compositions.get(key) or ""
        state = classify(roots[folder], rel, digest)
        counts.setdefault(kind, Counter())[state] += 1
        if state != "present":
            token = hashlib.sha256((folder + "/" + rel).encode()).hexdigest()
            defects.add((kind, key, index, state, token))
            paths.setdefault(kind, set()).add(token)

    site.references(db, roots["files"].parent, inspect=inspect)
    for key, path in db.execute("SELECT id,path FROM audio_clip WHERE path<>''"):
        inspect("audio_clip", "files" if path.startswith("audio/") else "jobs", key, path)
    for key, path in db.execute("SELECT id,cover_path FROM project WHERE cover_path<>''"):
        inspect("cover", "files", key, path)
    for key, first, last in db.execute("SELECT id,first_frame_image,last_frame_image FROM shot"):
        inspect("first_frame", "files", key, first)
        inspect("last_frame", "files", key, last)
    for key, pid, eid, archive, digest in db.execute(
        "SELECT id,project_id,episode_id,archive_key,sha256 FROM delivery_package"
    ):
        inspect("delivery", "files", key, f"delivery/{pid}/{eid}/{archive}.zip", digest=digest)
    return {"counts": counts, "unavailable_paths": {k: len(v) for k, v in paths.items()},
            "issues": sorted(defects)}


def compare(current: dict, baseline: dict, previous: dict) -> dict:
    """固定基线 + 上轮。警报不因第二天再次看见同一个缺件而消失。"""
    now, known, last = (set(map(tuple, item["issues"])) for item in (current, baseline, previous))
    return {"outside_baseline": sorted(now - known), "new": sorted(now - last),
            "no_longer_missing": sorted(last - now), "known": len(now & known)}


def live():
    before = site.idle_state(site.backup.DB_PATH)
    with site.read_only(site.backup.DB_PATH) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        data = scan(db, site.backup._layout())
    site.check_window(before, before, site.idle_state(site.backup.DB_PATH))
    return data


def frozen(source: Path):
    source = source.absolute()
    with site.backup._offline_db(source / "platform.db") as db:
        return scan(db, {name: source / name for name in ("files", "workspace", "jobs")})
