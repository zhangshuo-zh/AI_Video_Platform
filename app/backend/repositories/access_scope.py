"""查询用于鉴权的最小数据。权限级别与错误响应由 access 决定。"""
import sqlite3

from db import get_conn


# 间接挂靠的实体要先绕回项目：分镜经分集，资产与文档直接挂项目
_PROJECT_OF = {
    "episode": "SELECT project_id FROM episode WHERE id = ?",
    "shot": """SELECT e.project_id FROM shot s
                 JOIN episode e ON e.id = s.episode_id WHERE s.id = ?""",
    "asset": "SELECT project_id FROM asset WHERE id = ?",
    # 文档一定挂项目（不像资产有全局池），所以它能走 ensure_by，不需要 ensure_asset 那种特判
    "document": "SELECT project_id FROM document WHERE id = ?",
    # 作业一定挂项目；删项目时 Job 行随外键 CASCADE 走
    "job": "SELECT project_id FROM job WHERE id = ?",
}



def user_project_ids(user_id: int) -> set[int]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id FROM project WHERE owner_id = ?
               UNION
               SELECT project_id AS id FROM project_member WHERE user_id = ?""",
            (user_id, user_id),
        ).fetchall()
    return {int(row["id"]) for row in rows}


def project_of(kind: str, target_id: int) -> int | None:
    with get_conn() as conn:
        row = conn.execute(_PROJECT_OF[kind], (target_id,)).fetchone()
    return row["project_id"] if row else None



def project(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM project WHERE id = ?", (project_id,)).fetchone()


def is_project_member(conn: sqlite3.Connection, project_id: int, user_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM project_member WHERE project_id = ? AND user_id = ?",
        (project_id, user_id),
    ).fetchone() is not None


def asset(asset_id: int) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("SELECT id, project_id, name FROM asset WHERE id = ?", (asset_id,)).fetchone()
