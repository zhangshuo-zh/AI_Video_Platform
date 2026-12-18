"""All SQL used by training and artifact retention."""
import json
import re

from db import get_conn


def protection(conn, project):
    protected: set[int] = set()
    # Include cross-project dependencies and future tables with job_id columns.
    for table, column in conn.execute("""SELECT t.name, p.name FROM sqlite_master t,
        pragma_table_info(t.name) p WHERE t.type='table' AND t.name != 'storage_record' AND
        (p.name='job_id' OR p.name LIKE '%_job_id')"""):
        if re.fullmatch(r'\w+', table) and re.fullmatch(r'\w+', column):
            protected.update(r[0] for r in conn.execute(
                f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL'))
    protected.update(row[0] for row in conn.execute("SELECT target_id FROM review_item WHERE target_kind='job'"))
    for row in conn.execute("""SELECT params_json,input_refs_json,source_inputs_json,segment_source_json
                                FROM job UNION ALL SELECT timeline_json, params_json, output_path, NULL FROM composition"""):
        for text in row:
            if text:
                protected.update(int(i) for i in re.findall(r'(?:\b(\d+)(?=/outputs/))', text))
                protected.update(int(i) for i in re.findall(r'"[^"]*job_id"\s*:\s*"?(\d+)', text))
    return protected


def storage_snapshot(project):
    with get_conn() as c:
        saved = {(r['job_id'], r['name']): r for r in c.execute(
            'SELECT s.* FROM storage_record s JOIN job j ON j.id=s.job_id WHERE j.project_id=?', (project,))}
        return protection(c, project), saved, c.execute(
            'SELECT * FROM job WHERE project_id=? ORDER BY id DESC', (project,)).fetchall()


def item(c, project, jid, name):
    return (c.execute('SELECT * FROM job WHERE id=? AND project_id=?', (jid, project)).fetchone(),
            c.execute('SELECT * FROM storage_record WHERE job_id=? AND name=?', (jid, name)).fetchone())


def record(c, jid, name, action, archive, digest, actor):
    c.execute("""INSERT OR REPLACE INTO storage_record
        (job_id,name,pinned,archive,proof,actor) VALUES(?,?,?,?,?,?)""",
              (jid, name, int(action == 'pin'), archive, digest, actor))


def assets(project):
    with get_conn() as c:
        return {row['id']: (row['name'], json.loads(row['ref_images'] or '[]'))
                for row in c.execute('SELECT id,name,ref_images FROM asset WHERE project_id=?', (project,))}


def tasks(project, provider):
    with get_conn() as c:
        return [dict(row) for row in c.execute("""SELECT j.id,j.status,j.progress,j.error_message,
           j.prompt_snapshot AS name, r.name AS approved, r.tier, r.release_job_id,
           json_extract(j.resources_json, '$.lora_sha256') AS digest FROM job j LEFT JOIN training_review r ON j.id=r.job_id
           WHERE j.project_id=? AND j.provider_code=? ORDER BY j.id DESC LIMIT 40""", (project, provider))]


def active(c, project, provider, version):
    return c.execute("""SELECT id FROM job WHERE project_id=? AND provider_code=?
        AND source_version=? AND status IN ('queued','starting','running','cancel_requested')""",
                     (project, provider, version)).fetchone()


def latest(project, jid, digest):
    with get_conn() as c:
        return c.execute("""SELECT id,status,error_message,
            json_extract(resources_json, '$.audit') AS audit, json_extract(params_json, '$.audit') AS spec
            FROM job WHERE project_id=?
            AND provider_code='lora-compare' AND source_version=? ORDER BY id DESC LIMIT 1""",
                         (project, f'{jid}:{digest}')).fetchone()


def approval(c, jid):
    return c.execute('SELECT * FROM training_review WHERE job_id=?', (jid,)).fetchone()


def approve(c, jid, digest, name, actor, compare_id):
    c.execute('INSERT INTO training_review(job_id,digest,name,actor,comparison_job_id) VALUES(?,?,?,?,?)',
              (jid, digest, name, actor, compare_id))


def promote(c, jid, actor, comparison):
    c.execute("""UPDATE training_review SET tier='release', release_job_id=?, released_by=?,
                 released_at=CURRENT_TIMESTAMP WHERE job_id=? AND tier='trial'""", (comparison, actor, jid))


def registered(name):
    with get_conn() as c:
        return c.execute("""SELECT r.*, json_extract(j.params_json,'$.plan.base') AS base
            FROM training_review r JOIN job j ON j.id=r.job_id WHERE r.name=? COLLATE NOCASE""",
                         (name,)).fetchone()


def character(project, asset):
    with get_conn() as c:
        return c.execute("""SELECT image_purposes,appearance_attrs,consistency_prompt_en FROM asset WHERE project_id=? AND id=?
                          AND kind='character'""", (project, asset)).fetchone()


def released_adapters(project, asset, provider):
    """Only list single-character releases owned by this project, including older jobs."""
    with get_conn() as c:
        return [dict(r) for r in c.execute("""
            SELECT j.id, r.name, r.digest, json_extract(j.params_json, '$.plan.base') AS base
            FROM training_review r JOIN job j ON r.job_id=j.id
            WHERE j.project_id=? AND j.provider_code=? AND j.status='succeeded' AND r.tier='release'
              AND r.digest=json_extract(j.resources_json, '$.lora_sha256')
              AND json_array_length(j.params_json, '$.plan.samples') > 0
              AND NOT EXISTS (
                SELECT 1 FROM json_each(j.params_json, '$.plan.samples') s
                WHERE json_extract(s.value, '$.asset') IS NOT ?
              )
            ORDER BY j.id DESC""", (project, provider, asset))]
