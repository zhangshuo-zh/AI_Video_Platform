"""Independent image evidence. Never mix hand checks into signed four-frame labels."""

from __future__ import annotations
import json
from db import get_conn, transaction


def list_for(project):
    with get_conn() as db:
        result = db.execute(
            """SELECT id,title,digest,report,created_at,
            focus IS NOT NULL AS focused,proposal IS NOT NULL AS proposed
            FROM hand_sample WHERE project_id=? ORDER BY id DESC""",
            (project,),
        ).fetchall()
        return [
            dict(
                id=r["id"],
                title=r["title"],
                digest=r["digest"],
                created=r["created_at"],
                focused=bool(r["focused"]),
                proposed=bool(r["proposed"]),
                report=json.loads(r["report"]),
            )
            for r in result
        ]


def get(project, key):
    with get_conn() as db:
        return db.execute(
            "SELECT * FROM hand_sample WHERE project_id=? AND id=?", (project, key)
        ).fetchone()


def add(project, actor, title, digest, source, focus, proposal, report):
    with transaction() as db:
        if (
            db.execute(
                "SELECT count(*) FROM hand_sample WHERE project_id=?", (project,)
            ).fetchone()[0]
            >= 64
        ):
            raise ValueError("本项目已存 64 份手部样本，请先移出旧样本")
        row = db.execute(
            """INSERT INTO hand_sample(project_id,title,digest,source,focus,proposal,report,created_by)
              VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(project_id,digest) DO NOTHING""",
            (
                project,
                title,
                digest,
                source,
                focus,
                proposal,
                json.dumps(report, allow_nan=False),
                actor,
            ),
        )
        if not row.rowcount:
            raise ValueError("此画面与参考已入库，请打开原记录")
        return row.lastrowid


def remove(project, key):
    with transaction() as db:
        return (
            db.execute(
                "DELETE FROM hand_sample WHERE project_id=? AND id=?", (project, key)
            ).rowcount
            == 1
        )
