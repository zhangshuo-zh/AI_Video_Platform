"""Only approved supplements enter the training inventory. Asset galleries stay unchanged."""
import json
import re

from db import get_conn


def rows(project, key=None, *, approved=False):
    with get_conn() as c:
        query = """SELECT s.*,a.name,j.status AS job_status,j.error_message,
                json_extract(j.resources_json,'$.sample_proof') AS job_proof,
                r.status AS repair_status, r.error_message AS repair_error,
                json_extract(r.resources_json,'$.sample_proof') AS repair_proof,
                json_extract(r.resources_json,'$.repair_stats') AS repair_stats
                FROM training_supplement s JOIN asset a ON a.id=s.asset_id
                LEFT JOIN job j ON j.id=s.job_id AND j.project_id=a.project_id
                LEFT JOIN job r ON r.id=json_extract(s.spec_json,'$.repair.job')
                    AND r.project_id=a.project_id AND r.provider_code='lora-sample'
                WHERE a.kind='character' AND a.project_id=?"""
        args = [project]
        if key is not None:
            query += ' AND s.id=?'
            args.append(key)
        elif approved:
            query += " AND s.status='approved'"
        else:
            query += """ AND (s.status<>'rejected' OR s.id IN (
                SELECT t.id FROM training_supplement t JOIN asset b ON b.id=t.asset_id
                WHERE b.project_id=? AND t.status='rejected' ORDER BY t.id DESC LIMIT 30))"""
            args.append(project)
        return [dict(r, spec=json.loads(r['spec_json'])) for r in c.execute(query + ' ORDER BY s.id DESC', args)]


def files(*, asset=None, project=None):
    with get_conn() as c:
        data = c.execute("""SELECT a.id,s.ref,s.spec_json
                FROM training_supplement s JOIN asset a ON a.id=s.asset_id
                WHERE a.id=? OR a.project_id=?""", (asset, project))
        found: set[str] = set()
        for aid, current, raw in data:
            spec = json.loads(raw)
            refs = [current, spec.get('depth_ref'), spec.get('repair', {}).get('ref')]
            for change in spec.get('repair_history', []):
                refs.extend((change.get('before_ref'), change.get('ref')))
            found.update(ref for ref in refs if isinstance(ref, str)
                         and re.fullmatch(rf'{aid}/training-[a-f0-9]{{32}}\.png', ref))
        return sorted(found)


def available(c, project, asset, slots):
    if not c.execute("SELECT 1 FROM asset WHERE id=? AND project_id=? AND kind='character'",
                     (asset, project)).fetchone():
        raise ValueError('当前角色已不可用')
    for row in c.execute("SELECT slot,status FROM training_supplement WHERE asset_id=? AND status!='rejected'", (asset,)):
        if row[1] == 'pending' and 'correct' in (set(slots) | {row[0]}):
            raise ValueError('正面修正与其他补图请分批审核，先处理待审候选')
        if row[0] in slots:
            raise ValueError('该用途已有候选或已通过，请刷新查看，需重做时先退回')


def insert(c, asset, spec, actor, *, job=None, ref=None, proof=None):
    return c.execute("""INSERT INTO training_supplement(asset_id,slot,spec_json,actor,job_id,ref,proof)
            VALUES(?,?,?,?,?,?,?)""", (asset, spec['slot'], json.dumps(spec, ensure_ascii=False), actor,
                                      job, ref, proof)).lastrowid


def require_pending(c, row):
    if not c.execute(
        "SELECT 1 FROM training_supplement WHERE id=? AND asset_id=? AND status='pending' AND spec_json=?",
        (row['id'], row['asset_id'], row['spec_json']),
    ).fetchone():
        raise ValueError('待修图已变化，请刷新')


def update_repair(c, row, spec, *, adopted=None):
    """A stale worker or reviewer cannot replace a different proposal or a newer inspection."""
    ref, proof = adopted or (row['ref'], row['proof'])
    if not c.execute("""UPDATE training_supplement SET spec_json=?, ref=?, proof=?, inspected_json=?
            WHERE id=? AND status='pending' AND spec_json=? AND inspected_json IS ?""",
            (json.dumps(spec, ensure_ascii=False), ref, proof, None if adopted else row['inspected_json'],
             row['id'], row['spec_json'], row['inspected_json'])).rowcount:
        raise ValueError('待修候选或审核记录有变化，请刷新')


def record_check(c, key, report):
    if not c.execute("""UPDATE training_supplement SET inspected_json=? WHERE id=? AND status='pending'""",
                     (json.dumps(report, ensure_ascii=False), key)).rowcount:
        raise ValueError('候选已被处理')


def decide(c, row, actor, status, ref, proof, note):
    if not c.execute("""UPDATE training_supplement SET status=?,reviewer=?,reviewed_at=CURRENT_TIMESTAMP,
            note=?,ref=?,proof=? WHERE id=? AND status='pending' AND spec_json=? AND inspected_json IS ?""",
                     (status, actor, note, ref, proof, row['id'], row['spec_json'], row['inspected_json'])).rowcount:
        raise ValueError('候选或审核证据已更新，请刷新')
