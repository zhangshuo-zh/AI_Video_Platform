"""每版对象检查项保留一份样本，项目隔离由成片外键确定。"""
import json

from db import get_conn, transaction
from .composition_quality import _current


def insert(row, user_id, request, evidence):
    with transaction() as conn:
        if not _current(conn, row):
            return None
        result = conn.execute("""INSERT INTO visual_sample
            (composition_id,pair,asset_id,code,category,truth,evidence_json,created_by)
            SELECT composition_id,?,?,?,?,?,?,? FROM composition_quality
            WHERE composition_id=? AND token=? AND output_sha256=?
            ON CONFLICT(composition_id,pair,asset_id,code) DO NOTHING""",
                              (request.key, request.asset_id, request.code, request.category, request.truth,
                               json.dumps(evidence, ensure_ascii=False, allow_nan=False), user_id,
                               row["id"], request.token, row["sha256"]))
        return result.lastrowid if result.rowcount else None


def samples(project_id, category=None, code=None):
    with get_conn() as conn:
        return conn.execute("""SELECT s.*, c.version, c.episode_id, e.seq AS episode_seq
            FROM visual_sample s JOIN composition c ON s.composition_id=c.id JOIN episode e ON e.id=c.episode_id
            WHERE c.project_id=? AND (? IS NULL OR s.category=?) AND (? IS NULL OR s.code=?)
            ORDER BY s.id DESC""", (project_id, category, category, code, code)).fetchall()


def remove(project_id, sample_id):
    with transaction() as conn:
        return conn.execute("""DELETE FROM visual_sample WHERE id=? AND composition_id IN
                           (SELECT id FROM composition WHERE project_id=?)""", (sample_id, project_id)).rowcount == 1
