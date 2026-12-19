"""Project-scoped story entries and lightweight reference indices."""
import json
import sqlite3
from typing import Any

from db import get_conn
from repositories.projects import touch


def catalog(pid: int) -> dict[str, list[sqlite3.Row]]:
    with get_conn() as conn:
        return {
            "entries": conn.execute(
                "SELECT * FROM story_entry WHERE project_id=? ORDER BY kind, story_order, id", (pid,)
            ).fetchall(),
            "assets": conn.execute(
                "SELECT id, kind, name FROM asset WHERE project_id=? OR project_id IS NULL", (pid,)
            ).fetchall(),
            "episodes": conn.execute(
                "SELECT id, seq, title FROM episode WHERE project_id=? ORDER BY seq", (pid,)
            ).fetchall(),
            "documents": conn.execute(
                """SELECT id, title, kind, episode_id, COALESCE(git_commit,'') AS git_commit
                   FROM document WHERE project_id=? ORDER BY title, id""", (pid,)
            ).fetchall(),
            "shots": conn.execute(
                """SELECT s.id, s.episode_id, s.seq, substr(s.summary,1,240) AS summary,
                          s.revision, s.asset_ids, s.variant_ids
                   FROM shot s JOIN episode e ON e.id=s.episode_id
                   WHERE e.project_id=? ORDER BY e.seq, s.seq""", (pid,)
            ).fetchall(),
        }


def save(pid: int, values: dict[str, Any], entry_id: int | None) -> sqlite3.Row:
    fields = {**values, "project_id": pid, "id": entry_id,
              "assets": json.dumps(values["asset_ids"]), "basis": json.dumps(values["basis"])}
    with get_conn() as conn:
        if entry_id is None:
            entry_id = conn.execute(
                """INSERT INTO story_entry
                   (project_id, kind, title, body, concern, time_label, story_order,
                    rule_id, episode_id, shot_id, document_id, asset_ids_json, basis_json)
                   VALUES (:project_id, :kind, :title, :body, :concern, :time_label, :story_order,
                           :rule_id, :episode_id, :shot_id, :document_id, :assets, :basis)""", fields
            ).lastrowid
        else:
            conn.execute(
                """UPDATE story_entry SET title=:title, body=:body, concern=:concern,
                     time_label=:time_label, story_order=:story_order, rule_id=:rule_id,
                     episode_id=:episode_id, shot_id=:shot_id, document_id=:document_id,
                     asset_ids_json=:assets, basis_json=:basis, revision=revision+1,
                     updated_at=datetime('now','localtime')
                   WHERE project_id=:project_id AND id=:id AND revision=:expected_revision""", fields
            )
        touch(conn, "project", pid)
        row = conn.execute(
            "SELECT * FROM story_entry WHERE project_id=? AND id=?", (pid, entry_id)
        ).fetchone()
        assert row is not None
        return row


def remove(pid: int, entry_id: int, revision: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM story_entry WHERE project_id=? AND id=? AND revision=?",
                     (pid, entry_id, revision))
        touch(conn, "project", pid)
