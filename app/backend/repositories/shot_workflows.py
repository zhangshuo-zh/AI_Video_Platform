"""项目内的镜头工作流。写入在调用方的授权事务中完成。"""
import json
import sqlite3

from db import get_conn


class WorkflowConflict(Exception):
    pass


def _view(row):
    value = dict(row)
    value["definition"] = json.loads(value.pop("definition_json"))
    return value


def list_presets(project_id: int) -> list[dict]:
    with get_conn() as conn:
        return [_view(row) for row in conn.execute(
            "SELECT * FROM shot_workflow WHERE project_id=? ORDER BY name,id", (project_id,))]


def save(conn, project_id: int, name: str, definition: str, *, preset_id=None, revision=None):
    try:
        if preset_id is None:
            preset_id = conn.execute(
                "INSERT INTO shot_workflow(project_id,name,definition_json) VALUES(?,?,?)",
                (project_id, name, definition)).lastrowid
        else:
            result = conn.execute(
                """UPDATE shot_workflow SET name=?, definition_json=?, revision=revision+1,
                   updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND id=? AND revision=?""",
                (name, definition, project_id, preset_id, revision))
            if not result.rowcount:
                raise WorkflowConflict("预设已更新或删除，请刷新后重新选择")
    except sqlite3.IntegrityError as exc:
        raise WorkflowConflict("项目里已有同名预设，请换个名称") from exc
    return _view(conn.execute("SELECT * FROM shot_workflow WHERE project_id=? AND id=?",
                              (project_id, preset_id)).fetchone())


def delete(conn, project_id: int, preset_id: int, revision: int):
    if not conn.execute("DELETE FROM shot_workflow WHERE project_id=? AND id=? AND revision=?",
                        (project_id, preset_id, revision)).rowcount:
        raise WorkflowConflict("预设已更新或删除，请刷新后重新选择")
