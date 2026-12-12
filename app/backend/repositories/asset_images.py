"""候选审选、资产与形态参考图的读写。"""
import json

from db import get_conn


def review_states(asset_id: int, job_id: int) -> dict[int, str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT artifact_index, state FROM asset_candidate_review WHERE asset_id = ? AND job_id = ?",
            (asset_id, job_id),
        )
        return {row["artifact_index"]: row["state"] for row in rows}


def set_review_state(conn, asset_id: int, job_id: int, index: int, state: str) -> None:
    key = (asset_id, job_id, index)
    if state == "pending":
        conn.execute("DELETE FROM asset_candidate_review WHERE asset_id = ? AND job_id = ? AND artifact_index = ?", key)
    else:
        conn.execute(
            """INSERT INTO asset_candidate_review(asset_id, job_id, artifact_index, state)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(asset_id, job_id, artifact_index) DO UPDATE SET state = excluded.state""",
            (*key, state),
        )


def archived_indexes(conn, asset_id: int, job_id: int) -> set[int]:
    return {row["artifact_index"] for row in conn.execute(
        """SELECT artifact_index FROM asset_candidate_review
           WHERE asset_id = ? AND job_id = ? AND state = 'archived'""",
        (asset_id, job_id),
    )}


def save_purposes(conn, asset_id: int, variant_id: int | None, purposes: dict) -> None:
    if variant_id is None:
        conn.execute("UPDATE asset SET image_purposes = ? WHERE id = ?",
                     (json.dumps(purposes, ensure_ascii=False), asset_id))
    else:
        conn.execute("UPDATE asset_variant SET image_purposes = ? WHERE id = ?",
                     (json.dumps(purposes, ensure_ascii=False), variant_id))


def save_upscale(conn, asset_id: int, images: list[str], purposes: dict) -> None:
    conn.execute(
        """UPDATE asset SET ref_images = ?, image_purposes = ?,
           updated_at = datetime('now','localtime') WHERE id = ?""",
        (json.dumps(images, ensure_ascii=False), json.dumps(purposes, ensure_ascii=False), asset_id),
    )


def character_images(project_id: int):
    with get_conn() as conn:
        return conn.execute(
            """SELECT id, name, ref_images, image_purposes
                 FROM asset
                WHERE project_id = ? AND kind = 'character'
                ORDER BY id DESC""",
            (int(project_id),),
        ).fetchall()


def record_lineage(conn, asset_id, variant_id, derived, parent, digest):
    table = "asset_variant" if variant_id is not None else "asset"
    conn.execute(
        f"""UPDATE {table} SET image_lineage_json = json_patch(image_lineage_json, ?)
            WHERE id = ? AND EXISTS (SELECT 1 FROM json_each(ref_images) WHERE value = ?)""",
        (json.dumps({derived: {"parent_path": parent, "parent_sha256": digest}}),
         variant_id or asset_id, derived),
    )
