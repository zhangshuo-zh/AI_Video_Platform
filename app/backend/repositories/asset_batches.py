"""资产生成批次。跨步骤写入借用调用方的事务，调度查询只读取当前可推进的步骤。"""
from db import get_conn


_FROM = """
FROM asset_generation_step s
JOIN asset_generation_batch b ON b.id = s.batch_id
LEFT JOIN asset_generation_step lead ON lead.batch_id = b.id AND lead.position = 0
LEFT JOIN job j ON j.id = s.job_id
"""


def find_batch(conn, project_id, request_key):
    return conn.execute(
        """SELECT * FROM asset_generation_batch WHERE project_id = ? AND request_key = ?""",
        (project_id, request_key),
    ).fetchone()


def insert_batch(conn, project_id, asset_id, variant_id, user_id, request_key, encoded, steps):
    batch_id = conn.execute(
        """INSERT INTO asset_generation_batch
           (project_id, asset_id, variant_id, created_by, request_key, request_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (project_id, asset_id, variant_id, user_id, request_key, encoded),
    ).lastrowid
    conn.executemany(
        """INSERT INTO asset_generation_step
           (batch_id, position, purpose, label, depends_on_first, request_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [(batch_id, i, *fields) for i, fields in enumerate(steps)],
    )
    conn.execute(
        """UPDATE asset_generation_step SET status = 'superseded'
           WHERE status = 'pending' AND job_id IS NULL AND id IN (
               SELECT s.id FROM asset_generation_batch b
               JOIN asset_generation_step matched ON matched.batch_id = b.id
               JOIN asset_generation_step s ON s.batch_id = b.id
               WHERE b.asset_id = ? AND b.variant_id IS ? AND b.id < ?
                 AND matched.status = 'pending' AND matched.job_id IS NULL
                 AND matched.purpose IN (SELECT purpose FROM asset_generation_step WHERE batch_id = ?)
                 AND (s.id = matched.id OR (matched.position = 0 AND s.depends_on_first = 1))
           )""",
        (asset_id, variant_id, batch_id, batch_id),
    )
    return batch_id


def _rows(conn, predicate, args):
    return conn.execute(
        f"""SELECT s.*, b.variant_id, lead.status AS lead_status, j.status AS job_status,
                   j.execution_mode AS job_mode
            {_FROM}
            WHERE {predicate} ORDER BY b.id DESC, s.position""",
        args,
    ).fetchall()


def batch_rows(conn, batch_id):
    return _rows(conn, "b.id = ?", (batch_id,))


def recent_rows(project_id, asset_id):
    with get_conn() as conn:
        return _rows(conn, """b.project_id = ? AND b.asset_id = ? AND
                (b.id IN (SELECT id FROM asset_generation_batch WHERE project_id = ? AND asset_id = ?
                          ORDER BY id DESC LIMIT 8)
                 OR EXISTS (SELECT 1 FROM asset_generation_step open_step
                            WHERE open_step.batch_id = b.id AND open_step.status IN ('pending', 'failed')))""",
                      (project_id, asset_id, project_id, asset_id))


def get_step(conn, project_id, asset_id, step_id):
    return conn.execute(
        f"""SELECT s.*, b.created_by, b.variant_id {_FROM}
            WHERE b.project_id = ? AND b.asset_id = ? AND s.id = ?""",
        (project_id, asset_id, step_id),
    ).fetchone()


def reset_step(conn, step_id):
    conn.execute("UPDATE asset_generation_step SET status = 'pending', error = '' WHERE id = ?", (step_id,))


def pending_step(conn, step_id):
    return conn.execute(
        """SELECT s.position, s.batch_id, s.request_json, b.asset_id, b.variant_id
           FROM asset_generation_step s JOIN asset_generation_batch b ON b.id = s.batch_id
           WHERE s.id = ? AND s.status = 'pending'""", (step_id,),
    ).fetchone()


def mark_imported(conn, step_id, path, digest):
    conn.execute(
        """UPDATE asset_generation_step SET status = 'imported', imported_path = ?, imported_sha256 = ?
           WHERE id = ?""", (path, digest, step_id),
    )


def children(conn, batch_id):
    return conn.execute(
        """SELECT imported_path FROM asset_generation_step
           WHERE batch_id = ? AND position > 0 AND status = 'imported'""", (batch_id,))


def first_step(conn, batch_id):
    return conn.execute(
        """SELECT imported_path, imported_sha256 FROM asset_generation_step
           WHERE batch_id = ? AND position = 0""", (batch_id,)).fetchone()


def can_dispatch(conn, step_id):
    return conn.execute(
        "SELECT 1 FROM asset_generation_step WHERE id = ? AND status = 'pending' AND job_id IS NULL",
        (step_id,),
    ).fetchone() is not None


def assign_job(conn, step_id, job_id):
    conn.execute("UPDATE asset_generation_step SET job_id = ? WHERE id = ?", (job_id, step_id))


def follow_retry(step_id, job_id):
    with get_conn() as conn:
        conn.execute("UPDATE asset_generation_step SET job_id = ?, status = 'pending', error = '' WHERE id = ?",
                     (job_id, step_id))


def supersede_if_newer(conn, asset_id, variant_id, step):
    newer = conn.execute(
        """SELECT 1 FROM asset_generation_step s JOIN asset_generation_batch b ON b.id = s.batch_id
           WHERE b.asset_id = ? AND b.variant_id IS ? AND s.purpose = ? AND s.id > ?
             AND s.status = 'imported' LIMIT 1""",
        (asset_id, variant_id, step["purpose"], step["id"]),
    ).fetchone()
    if newer:
        conn.execute(
            """UPDATE asset_generation_step SET status = 'superseded' WHERE batch_id = ?
               AND (id = ? OR (? = 0 AND depends_on_first = 1 AND status != 'imported'))""",
            (step["batch_id"], step["id"], step["position"]),
        )
    return bool(newer)


def mark_failed(step_id, status, detail):
    with get_conn() as conn:
        conn.execute("UPDATE asset_generation_step SET status = 'failed', error = ? WHERE id = ? AND status = ?",
                     (str(detail)[:500], step_id, status))


def due_steps(limit: int):
    selection = f"""SELECT s.*, b.project_id, b.asset_id, b.variant_id, b.created_by, lead.imported_path AS lead_path
                    {_FROM}
                    WHERE (s.status = 'pending' OR (s.status = 'failed' AND j.superseded_by_job_id IS NOT NULL))
                      AND (s.depends_on_first = 0 OR lead.status = 'imported')
                      AND (j.status IS NULL OR j.status NOT IN ('queued','starting','running','cancel_requested'))
                    ORDER BY s.id LIMIT ?"""
    with get_conn() as conn:
        return conn.execute(selection, (limit,)).fetchall()
