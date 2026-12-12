"""通知的持久化、可见范围筛选与已读记录。"""
import json
import sqlite3

from db import get_conn


def insert(*, kind: str, level: str, title: str, body: str, page: str,
           params: dict, audience: str, dedupe_key: str) -> int | None:
    with get_conn() as conn:
        # 去重：同一 (kind, audience, dedupe_key) 已有**未结**条目就不再发。
        # "未结"的定义＝还没人把它标记成已解决；这里用 dedupe_key 本身做判据——
        # 有 dedupe_key 就按它去重，没有就每次都发。
        if dedupe_key:
            row = conn.execute(
                """SELECT id FROM notification
                    WHERE kind = ? AND audience = ? AND dedupe_key = ?
                    ORDER BY id DESC LIMIT 1""",
                (kind, audience, dedupe_key)).fetchone()
            if row is not None:
                return None
        cur = conn.execute(
            """INSERT INTO notification
                   (kind, level, title, body, link_page, link_params,
                    audience, dedupe_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (kind, level, title[:200], body[:2000], page,
             json.dumps(params, ensure_ascii=False, sort_keys=True),
             audience, dedupe_key[:120]))
        return int(cur.lastrowid)


def delete(*, kind: str, audience: str, dedupe_key: str) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """DELETE FROM notification
                WHERE kind = ? AND audience = ? AND dedupe_key = ?""",
            (kind, audience, dedupe_key))
        return cur.rowcount


def prune(keep_days: int) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """DELETE FROM notification
                 WHERE created_at < datetime('now','localtime',?)""",
            (f"-{keep_days} days",),
        )
        return cur.rowcount


def list_visible(uid: int, project_ids: list[int], admin: bool, limit: int,
                 unread_only: bool) -> tuple[list[sqlite3.Row], int]:
    where, params = _visible_clause(uid, project_ids, admin)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT n.*, (r.user_id IS NOT NULL) AS is_read
                  FROM notification n
             LEFT JOIN notification_read r
                    ON r.notification_id = n.id AND r.user_id = ?
                 WHERE {where}
                 {"AND r.user_id IS NULL" if unread_only else ""}
              ORDER BY n.id DESC LIMIT ?""",
            [uid] + params + [limit]).fetchall()
        unread = conn.execute(
            f"""SELECT COUNT(*) AS n
                  FROM notification n
             LEFT JOIN notification_read r
                    ON r.notification_id = n.id AND r.user_id = ?
                 WHERE {where} AND r.user_id IS NULL""",
            [uid] + params).fetchone()["n"]
    return rows, int(unread)


def mark_visible(uid: int, project_ids: list[int], admin: bool, ids: list[int] | None = None) -> int:
    where, params = _visible_clause(uid, project_ids, admin)
    if ids is not None:
        marks = ",".join("?" for _ in ids)
        with get_conn() as conn:
            # 一条 INSERT ... SELECT 落库：`WHERE id IN (…)` 之外再套可见性条件，
            # 不可见的行在 SELECT 阶段就不出现，`rowcount` 自然是"真标了几条"。
            cur = conn.execute(
                f"""INSERT OR IGNORE INTO notification_read (notification_id, user_id)
                    SELECT n.id, ? FROM notification n
                     WHERE n.id IN ({marks}) AND {where}""",
                [uid] + ids + params)
            return cur.rowcount
    with get_conn() as conn:
        cur = conn.execute(
            f"""INSERT OR IGNORE INTO notification_read (notification_id, user_id)
                SELECT n.id, ? FROM notification n WHERE {where}""",
            [uid] + params)
        return cur.rowcount


def _visible_clause(uid: int, project_ids: list[int], admin: bool) -> tuple[str, list[str]]:
    """这个人能看见哪些通知：`(WHERE 片段, 参数)`。

    `inbox()` 与 `mark_all_read()` **必须共用这一份**——两处各写一遍的话，
    任何一处后来改了范围（比如多支持一种 audience），另一处就会悄悄不一致，
    表现为"角标数着 3 条、点全部已读还剩 2 条"这种查不出原因的怪现象。
    """
    clauses = ["n.audience = ?"]
    params = [f"user:{uid}"]
    for pid in project_ids:
        clauses.append("n.audience = ?")
        params.append(f"project:{pid}")
    if admin:
        clauses.append("n.audience = 'config_admins'")
    return "(" + " OR ".join(clauses) + ")", params


def any_of_kind(kind: str) -> bool:
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM notification WHERE kind = ? LIMIT 1", (kind,)).fetchone() is not None


def delete_kind(kind: str) -> int:
    with get_conn() as conn:
        return conn.execute("DELETE FROM notification WHERE kind = ?", (kind,)).rowcount
