"""Immutable content, versioned role-specific approval. Large images are read on demand."""

from db import get_conn


def list_for(project):
    with get_conn() as c:
        rows = c.execute(
            """SELECT t.id,t.asset_id AS asset,t.name,t.proof,t.version,t.approved,
           a.name AS character,t.updated_at
           FROM training_prop_atlas t JOIN asset a ON a.id=t.asset_id
           WHERE a.project_id=? AND a.kind='character' ORDER BY approved DESC, t.id DESC""",
            (project,),
        )
        return [dict(r) for r in rows]


def read(project, key):
    with get_conn() as c:
        row = c.execute(
            """SELECT t.* FROM training_prop_atlas t JOIN asset a ON a.id=t.asset_id
                       WHERE t.id=? AND a.project_id=? AND a.kind='character'""",
            (key, project),
        ).fetchone()
        if not row:
            raise ValueError("标准图不可用，请刷新当前项目")
        return dict(row)


def add(c, project, asset, name, proof, payload, actor):
    if not c.execute(
        "SELECT 1 FROM asset WHERE id=? AND project_id=? AND kind='character'", (asset, project)
    ).fetchone():
        raise ValueError("角色不属于当前项目")
    r = c.execute(
        "SELECT id FROM training_prop_atlas WHERE asset_id=? AND proof=?", (asset, proof)
    ).fetchone()
    if r:
        return dict(id=r["id"], duplicate=True)
    cur = c.execute(
        "INSERT INTO training_prop_atlas(asset_id,name,proof,package,actor) VALUES(?,?,?,?,?)",
        (asset, name, proof, payload, actor),
    )
    return dict(id=cur.lastrowid, duplicate=False)


def sign(c, project, key, actor, decision):
    cursor = c.execute(
        """UPDATE training_prop_atlas SET approved=?, actor=?, version=version+1,
       updated_at=CURRENT_TIMESTAMP WHERE id=? AND proof=? AND version=? AND approved<>?
       AND asset_id IN(SELECT id FROM asset WHERE project_id=? AND kind='character')""",
        (
            decision.approved,
            actor,
            key,
            decision.proof,
            decision.version,
            decision.approved,
            project,
        ),
    )
    if cursor.rowcount != 1:
        raise ValueError("标准图状态已变更，请刷新")
    return dict(id=key, version=decision.version + 1, approved=decision.approved)
