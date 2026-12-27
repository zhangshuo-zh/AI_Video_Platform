"""All SQL used by training and artifact retention."""
import json
import re

from db import get_conn


# 历史资产、首尾帧和跨项目快照中可能直接保存输出路径，外键无法覆盖这些引用。
_OUTPUT_REF = re.compile(r'\b(\d{1,19})(?=/outputs/)|"[^"]*job_id"\s*:\s*"?(\d{1,19})\b')
_LEGACY_REF = re.compile(r'(?:^|/|jobs/)(\d{1,19})/')


def referenced_outputs(conn, *, legacy_prefix=False):
    ids: set[int] = set()
    for row in conn.execute("""
            SELECT params_json,input_refs_json,source_inputs_json,segment_source_json FROM job
            UNION ALL SELECT timeline_json,params_json,output_path,NULL FROM composition"""):
        for text in row:
            if text and ('job_id' in text or '/outputs/' in text):
                ids.update(int(a or b) for a, b in _OUTPUT_REF.findall(text))
    for row in conn.execute("""
            SELECT first_frame_image,last_frame_image FROM shot
            UNION ALL SELECT ref_images,NULL FROM asset
            UNION ALL SELECT ref_images,NULL FROM asset_variant"""):
        for text in row:
            if text:
                ids.update(int(a or b) for a, b in _OUTPUT_REF.findall(text))
                if legacy_prefix:
                    ids.update(int(n) for n in _LEGACY_REF.findall(text))
    return ids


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
    protected.update(referenced_outputs(conn))
    return protected


def storage_snapshot(project):
    with get_conn() as c:
        saved = {(r['job_id'], r['name']): r for r in c.execute(
            'SELECT s.* FROM storage_record s JOIN job j ON j.id=s.job_id WHERE j.project_id=?', (project,))}
        return protection(c, project), saved, c.execute(
            """SELECT id,provider_code,capability,created_at,status,result_paths_json,shot_id,
               rework_of_job_id,rework_issue_id FROM job WHERE project_id=? ORDER BY id DESC""",
            (project,)).fetchall()


def item(c, project, jid, name):
    return (c.execute('SELECT * FROM job WHERE id=? AND project_id=?', (jid, project)).fetchone(),
            c.execute('SELECT * FROM storage_record WHERE job_id=? AND name=?', (jid, name)).fetchone())


def record(c, jid, name, action, archive, digest, actor):
    c.execute("""INSERT OR REPLACE INTO storage_record
        (job_id,name,pinned,archive,proof,actor) VALUES(?,?,?,?,?,?)""",
              (jid, name, int(action in ('pin', 'restore')), archive, digest, actor))


def assets(project):
    with get_conn() as c:
        return {row['id']: (row['name'], json.loads(row['ref_images'] or '[]'))
                for row in c.execute('SELECT id,name,ref_images FROM asset WHERE project_id=?', (project,))}


def reference_files(project):
    owners: dict[int, dict] = {}
    with get_conn() as c:
        for aid, name, kind, raw in c.execute("""
            SELECT id,name,kind,ref_images FROM asset WHERE project_id=?
            UNION ALL SELECT a.id,a.name,a.kind,v.ref_images FROM asset_variant v
                      JOIN asset a ON a.id=v.asset_id WHERE a.project_id=?""", (project,project)):
            row = owners.setdefault(aid, dict(id=aid, name=name, kind=kind, refs=set()))
            refs = json.loads(raw or '[]')
            row['refs'].update(ref for ref in refs if isinstance(ref, str))
    return [dict(row, refs=sorted(row['refs'])) for row in owners.values()]


def subjects(project):
    with get_conn() as c:
        return [dict(id=r['id'], name=r['name'], kind=r['kind'], purposes=json.loads(r['image_purposes'] or '{}'))
                for r in c.execute('SELECT id,name,kind,image_purposes FROM asset WHERE project_id=? ORDER BY id',
                                   (project,))]


def tasks(project, provider):
    with get_conn() as c:
        return [dict(row) for row in c.execute("""SELECT j.id,j.status,j.progress,j.error_message,
           j.execution_mode, j.billable_status, j.prompt_snapshot AS name, j.elapsed_ms, j.created_at,
           json_extract(j.params_json, '$.plan') AS recipe, j.resources_json
           FROM job j WHERE j.project_id=? AND j.provider_code=?
           AND (j.id IN (SELECT id FROM job WHERE project_id=? AND provider_code=? ORDER BY id DESC LIMIT 40)
                OR j.status IN ('queued','starting','running','cancel_requested','needs_attention')
                OR EXISTS (SELECT 1 FROM training_review r WHERE r.job_id=j.id)
                -- 对照可能针对很早的权重。保留近期对照的训练轮次，结束时仍能读到结果。
                OR j.id IN (
                    SELECT CAST(substr(source_version,1,instr(source_version,':')-1) AS INTEGER)
                    FROM job WHERE project_id=? AND provider_code='lora-compare'
                    AND (status IN ('queued','starting','running','cancel_requested','needs_attention')
                         OR id IN (SELECT id FROM job WHERE project_id=? AND provider_code='lora-compare'
                                   ORDER BY id DESC LIMIT 40))))
           ORDER BY j.id DESC""", (project, provider, project, provider, project, project))]


def evidence(project, ids, versions):
    if not ids:
        return {}, {}
    with get_conn() as c:
        reviews = {(r['job_id'], r['checkpoint_step']): dict(r) for r in c.execute(
            """SELECT r.* FROM training_review r JOIN job j ON j.id=r.job_id
               WHERE j.project_id=? AND r.job_id IN (SELECT value FROM json_each(?))""", (project, json.dumps(ids)))}
        latest_rows = {r['source_version']: dict(r) for r in c.execute("""
            SELECT id,status,progress,error_message,source_version,json_extract(resources_json,'$.audit') AS audit,
                   json_extract(params_json, '$.audit') AS spec FROM job WHERE id IN (
              SELECT MAX(id) FROM job WHERE project_id=? AND provider_code='lora-compare'
                AND source_version IN (SELECT value FROM json_each(?)) GROUP BY source_version)""",
            (project, json.dumps(versions)))}
    return reviews, latest_rows


def active(c, project, provider, version):
    return c.execute("""SELECT id FROM job WHERE project_id=? AND provider_code=?
        AND source_version=? AND status IN ('queued','starting','running','cancel_requested')""",
                     (project, provider, version)).fetchone()


def latest(project, version):
    with get_conn() as c:
        return c.execute("""SELECT id,status,error_message,
            json_extract(resources_json, '$.audit') AS audit, json_extract(params_json, '$.audit') AS spec
            FROM job WHERE project_id=?
            AND provider_code='lora-compare' AND source_version=? ORDER BY id DESC LIMIT 1""",
                         (project, version)).fetchone()


def approval(c, jid, step):
    return c.execute('SELECT * FROM training_review WHERE job_id=? AND checkpoint_step=?', (jid, step)).fetchone()


def approve(c, jid, digest, name, actor, compare_id, step):
    c.execute('INSERT INTO training_review(job_id,digest,name,actor,comparison_job_id,checkpoint_step) VALUES(?,?,?,?,?,?)',
              (jid, digest, name, actor, compare_id, step))


def promote(c, jid, actor, comparison, step):
    c.execute("""UPDATE training_review SET tier='release', release_job_id=?, released_by=?,
                 released_at=CURRENT_TIMESTAMP WHERE job_id=? AND checkpoint_step=? AND tier='trial'""", (comparison, actor, jid, step))


def registered(name):
    with get_conn() as c:
        return c.execute("""SELECT r.*, j.project_id, json_extract(j.params_json,'$.plan.base') AS base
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
            SELECT j.id, r.name, r.digest, r.checkpoint_step, json_extract(j.params_json, '$.plan.base') AS base
            FROM training_review r JOIN job j ON r.job_id=j.id
            WHERE j.project_id=? AND j.provider_code=? AND j.status='succeeded' AND r.tier='release'
              AND r.digest=CASE WHEN r.checkpoint_step=0 THEN json_extract(j.resources_json, '$.lora_sha256')
                    ELSE json_extract(j.resources_json, '$.checkpoints.' || r.checkpoint_step) END
              AND json_array_length(j.params_json, '$.plan.samples') > 0
              AND NOT EXISTS (
                SELECT 1 FROM json_each(j.params_json, '$.plan.samples') s
                WHERE json_extract(s.value, '$.asset') IS NOT ?
              )
            ORDER BY j.id DESC""", (project, provider, asset))]


def datasets(project, actor):
    with get_conn() as c:
        return [dict(id=r['id'], created_at=r['created_at'], **json.loads(r['recipe'])) for r in c.execute(
            'SELECT * FROM training_dataset WHERE project_id=? AND actor=? ORDER BY id DESC', (project, actor))]


def save_dataset(project, actor, recipe):
    from db import transaction
    with transaction() as c:
        old = c.execute('SELECT id FROM training_dataset WHERE project_id=? AND actor=? AND recipe=?',
                        (project, actor, recipe)).fetchone()
        if old:
            return old['id']
        if c.execute('SELECT COUNT(*) FROM training_dataset WHERE project_id=? AND actor=?',
                     (project, actor)).fetchone()[0] >= 30:
            raise ValueError('已保存 30 份训练集，请先移除不需要的版本')
        return c.execute('INSERT INTO training_dataset(project_id,actor,recipe) VALUES(?,?,?)',
                         (project, actor, recipe)).lastrowid


def remove_dataset(project, actor, key):
    from db import transaction
    with transaction() as c:
        if not c.execute('DELETE FROM training_dataset WHERE project_id=? AND actor=? AND id=?',
                         (project, actor, key)).rowcount:
            raise ValueError('找不到当前项目下的个人训练集')


def library(project):
    with get_conn() as c:
        rows = c.execute("""SELECT j.id,j.prompt_snapshot AS name,r.name AS file,r.tier,r.checkpoint_step,
                            COALESCE(NULLIF(r.checkpoint_step,0),json_extract(j.params_json,'$.plan.steps')) AS steps
                            FROM training_review r JOIN job j ON j.id=r.job_id
                            WHERE j.project_id=? AND j.provider_code='sd-scripts' AND j.status='succeeded'
                            ORDER BY (r.tier='release') DESC,j.id DESC,r.checkpoint_step""", (project,))
        return [dict(row) for row in rows]


def record_meter(conn, jid, data):
    # One metered rental window. The invoice may also contain off-task idle time.
    conn.execute("""UPDATE job SET quantity=?, unit='hour', unit_price_micros=?, cost_micros=?,
                 currency='CNY',billable_status='pending_reconciliation',pricing_snapshot_json=?
                 WHERE id=? AND execution_mode='cloud' AND provider_code='sd-scripts'""",
                 (data['seconds']/3600, data['hourly_micros'], data['cost_micros'],
                  json.dumps(dict(source='training-node', seconds=data['seconds'])), jid))
