"""正式包台账。沿用合成版本与签字表，包号仅在成包后递增。"""
import json

from db import get_conn
from repositories.compositions import COMPOSITION_MODE_SQL


def history(project_id, episode_id):
    with get_conn() as conn:
        return conn.execute("""SELECT * FROM delivery_package WHERE project_id=? AND episode_id=?
                            ORDER BY revision DESC""", (project_id, episode_id)).fetchall()


def get(package_id):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM delivery_package WHERE id=?", (package_id,)).fetchone()


def find(key):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM delivery_package WHERE request_key=?", (key,)).fetchone()


def latest_version(row, mode):
    with get_conn() as conn:
        return conn.execute(f"""SELECT max(version) FROM composition c
            WHERE c.project_id=? AND c.episode_id=? AND {COMPOSITION_MODE_SQL}=?""",
                            (row["project_id"], row["episode_id"], mode)).fetchone()[0]


def pending(job, version, index):
    with get_conn() as conn:
        return conn.execute("""SELECT count(*) FROM review_issue
            WHERE job_id=? AND base_version=? AND artifact_index=? AND resolved_at IS NULL""",
                            (job, version, index)).fetchone()[0]


def revision(episode_id):
    with get_conn() as conn:
        return conn.execute("SELECT coalesce(max(revision),0)+1 FROM delivery_package WHERE episode_id=?",
                            (episode_id,)).fetchone()[0]


def insert(manifest, user_id, request_key, archive_key, digest, size):
    with get_conn() as conn:
        cur = conn.execute("""INSERT INTO delivery_package
            (project_id,episode_id,composition_id,revision,request_key,archive_key,sha256,bytes,
             created_at,created_by,manifest_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                           (manifest["project_id"], manifest["episode_id"], manifest["composition_id"],
                            manifest["revision"], request_key, archive_key, digest, size, manifest["created_at"],
                            user_id, json.dumps(manifest, ensure_ascii=False, allow_nan=False)))
        return get(cur.lastrowid)
