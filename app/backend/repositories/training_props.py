"""Character-scoped prop templates with optimistic edits."""

import json
import sqlite3

from db import get_conn


def catalog(project, asset=None):
    with get_conn() as c:
        rows = c.execute(
            """SELECT t.id,t.asset_id,t.name,t.version,t.parts_json
            FROM training_prop_template t JOIN asset a ON a.id=t.asset_id
            WHERE a.project_id=? AND a.kind='character' AND (? IS NULL OR a.id=?)
            ORDER BY t.id DESC""",
            (project, asset, asset),
        )
        return [
            dict(
                id=r["id"],
                asset=r["asset_id"],
                name=r["name"],
                version=r["version"],
                parts=json.loads(r["parts_json"]),
            )
            for r in rows
        ]


def active(c, asset, key, version):
    row = c.execute(
        "SELECT * FROM training_prop_template WHERE id=? AND asset_id=? AND version=?",
        (key, asset, version),
    ).fetchone()
    if not row:
        raise ValueError("道具模板已变更或不可用，请刷新后重新选择")
    return row


def change(c, asset, actor, request, value):
    key = request.template
    if key:
        row = active(c, asset, key, request.version)
        parts = json.loads(row["parts_json"])
    else:
        parts = {}
    view = request.view
    if view != "main":
        if request.component not in parts:
            raise ValueError("先保存该部件的主视角")
        views = parts[request.component].setdefault("views", {})
        if value is None:
            if view not in views:
                raise ValueError("未登记这个视角")
            del views[view]
            if not views:
                parts[request.component].pop("views")
        else:
            views[view] = value
    elif value is None:
        if request.component not in parts:
            raise ValueError("模板未登记该部件")
        del parts[request.component]
    else:
        attached = parts.get(request.component, {}).get("views")
        parts[request.component] = dict(value, views=attached) if attached else value
    if not parts:
        c.execute(
            "DELETE FROM training_prop_template WHERE id=? AND asset_id=? AND version=?",
            (key, asset, request.version),
        )
        return dict(removed=True)
    payload = json.dumps(parts, ensure_ascii=False)
    if key:
        changed = c.execute(
            """UPDATE training_prop_template SET parts_json=?,actor=?,version=version+1,
            updated_at=CURRENT_TIMESTAMP WHERE id=? AND asset_id=? AND version=?""",
            (payload, actor, key, asset, request.version),
        ).rowcount
        if not changed:
            raise ValueError("道具模板已变更，请刷新")
        return dict(id=key, version=request.version + 1)
    try:
        cur = c.execute(
            "INSERT INTO training_prop_template(asset_id,name,parts_json,actor) VALUES(?,?,?,?)",
            (asset, request.name, payload, actor),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("请检查角色或使用已有同名模板") from exc
    return dict(id=cur.lastrowid, version=1)
