"""候选审选、资产与形态参考图的读写。"""
import json

from db import get_conn


def record_import(image: dict, artifact_index: int) -> None:
    """与登记新文件复用同一事务，重复追加同一产物的两份拷贝分别记账。"""
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO asset_image_receipt(path, asset_id, variant_id, job_id, artifact_index)
               VALUES (?, ?, ?, ?, ?)""",
            (image["path"], image["asset_id"], image["variant_id"], image["source_job_id"], artifact_index),
        )


def current_imports(asset_id: int, project_id: int):
    """只给当前基础图、形态图返回本项目中有入库凭据的作业。生成目标本身不构成凭据。"""
    with get_conn() as conn:
        return conn.execute(
            """WITH registered(form, path) AS (
                 SELECT 0, i.value FROM asset a, json_each(a.ref_images) i WHERE a.id=:aid
                 UNION ALL
                 SELECT v.id, i.value FROM asset_variant v, json_each(v.ref_images) i WHERE v.asset_id=:aid
               ), receipts(form, path, job_id, idx) AS (
                 SELECT coalesce(variant_id, 0), path, job_id, artifact_index
                   FROM asset_image_receipt WHERE asset_id=:aid
                 UNION ALL
                 SELECT variant_key, path, job_id, artifact_index
                   FROM asset_candidate_import WHERE asset_id=:aid
                 UNION ALL
                 SELECT coalesce(b.variant_id, 0), s.imported_path, s.job_id, NULL
                   FROM asset_generation_batch b JOIN asset_generation_step s ON b.id=s.batch_id
                  WHERE b.project_id=:pid AND b.asset_id=:aid AND s.status='imported'
               )
               SELECT r.path, NULLIF(r.form, 0) AS variant_id, j.id AS job_id,
                      max(r.idx) AS artifact_index, j.model_code, j.created_at
                 FROM registered a JOIN receipts r ON r.form=a.form AND r.path=a.path
                 JOIN job j ON j.id=r.job_id AND j.project_id=:pid AND j.capability='image'
                GROUP BY r.form, r.path, j.id ORDER BY j.id DESC, artifact_index""",
            {"aid": asset_id, "pid": project_id},
        ).fetchall()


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
