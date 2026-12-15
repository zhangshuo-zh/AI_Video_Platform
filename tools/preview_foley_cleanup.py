"""只列出不被最新指针或成片快照引用的拟音版本，不删除文件。"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/backend"))
from config import DB_PATH, JOBS_DIR


def preview(db: Path, jobs: Path, project: int) -> list[str]:
    root = jobs / "foley" / str(project)
    if not root.is_dir():
        return []
    candidates = {p.name for p in root.iterdir() if re.fullmatch("[a-f0-9]{32}", p.name)
                  and (p / "recipe.json").is_file()}
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for (timeline,) in conn.execute("SELECT timeline_json FROM composition WHERE project_id=?", (project,)):
            snapshot = json.loads(timeline).get("foley")
            if snapshot:
                candidates.discard(snapshot["revision"])
    finally:
        conn.close()
    current = (root / "latest").read_text().strip()
    if not re.fullmatch("[a-f0-9]{32}", current):
        raise ValueError("拟音最新版本指针异常，取消预览")
    candidates.discard(current)
    return sorted(candidates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_id", type=int)
    args = parser.parse_args()
    print(json.dumps({"project_id": args.project_id, "preview_only": True,
                      "candidates": preview(DB_PATH, JOBS_DIR, args.project_id)}, indent=2))
