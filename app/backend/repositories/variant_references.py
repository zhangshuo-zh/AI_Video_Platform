"""命名形态引用。查询及更新都复用调用方的快照或写事务。"""
import json
import sqlite3

from config import FILES_DIR
from repositories.projects import touch


def variant(conn: sqlite3.Connection, variant_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM asset_variant WHERE id = ?", (variant_id,)).fetchone()


def references(variant_id: int, conn: sqlite3.Connection) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    shot_rows = conn.execute(
        """SELECT s.*, e.seq AS episode_seq, p.id AS project_id, p.name AS project_name
           FROM shot s JOIN episode e ON e.id = s.episode_id JOIN project p ON p.id = e.project_id
           WHERE EXISTS (SELECT 1 FROM json_each(s.variant_ids) j WHERE j.value = ?)
              OR EXISTS (SELECT 1 FROM json_each(s.reference_requirements) j
                         WHERE json_extract(j.value, '$.variant_id') = ?)
           ORDER BY p.id, e.seq, s.seq""", (variant_id, variant_id)).fetchall()
    presets = conn.execute(
        """SELECT e.id, e.seq AS episode_seq, e.asset_presets, p.id AS project_id,
                  p.name AS project_name, preset.key AS name
           FROM episode e JOIN project p ON p.id = e.project_id JOIN json_each(e.asset_presets) preset
           WHERE EXISTS (SELECT 1 FROM json_each(preset.value, '$.variant_ids') j WHERE j.value = ?)
           ORDER BY e.id, preset.key""", (variant_id,)).fetchall()
    return shot_rows, presets


def frame_rows(conn: sqlite3.Connection, paths: set[str]) -> list[sqlite3.Row]:
    if not paths:
        return []
    roots = (FILES_DIR.absolute(), FILES_DIR.resolve())
    candidates = {value for path in paths for value in (
        path, f"/files/{path}", f"files/{path}", f"/api/files/{path}", *(str(root / path) for root in roots),
    )}
    encoded = json.dumps(sorted(candidates), ensure_ascii=False)
    return conn.execute(
        """SELECT s.id, s.seq, s.first_frame_image, s.last_frame_image,
                  e.seq AS episode_seq, p.id AS project_id, p.name AS project_name
           FROM shot s JOIN episode e ON e.id = s.episode_id JOIN project p ON p.id = e.project_id
           WHERE s.first_frame_image IN (SELECT value FROM json_each(?))
              OR s.last_frame_image IN (SELECT value FROM json_each(?))
           ORDER BY p.id, e.seq, s.seq""", (encoded, encoded)).fetchall()


def update_shot(conn, shot_id: int, ids: list[int], requirements: list[dict]) -> None:
    conn.execute(
        """UPDATE shot SET variant_ids = ?, reference_requirements = ?,
                          revision = revision + 1, updated_at = datetime('now','localtime') WHERE id = ?""",
        (json.dumps(ids), json.dumps(requirements, ensure_ascii=False), shot_id),
    )
    touch(conn, "shot", shot_id)


def update_presets(conn, episode_id: int, data: dict) -> None:
    conn.execute("UPDATE episode SET asset_presets = ? WHERE id = ?",
                 (json.dumps(data, ensure_ascii=False), episode_id))
    touch(conn, "episode", episode_id)
