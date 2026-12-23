"""镜头状态参考和选片历史。写入跟随业务层事务。"""
import json

from db import get_conn


def board(shot_id, style):
    with get_conn() as conn:
        row = conn.execute("SELECT revision,slots_json FROM shot_flute_board WHERE shot_id=? AND style=?",
                           (shot_id, style)).fetchone()
        return (row["revision"], json.loads(row["slots_json"])) if row else (0, {})


def set_board(conn, shot_id, style, revision, slots):
    if board(shot_id, style)[0] != revision:
        return False
    conn.execute("""INSERT INTO shot_flute_board VALUES(?,?,?,?)
        ON CONFLICT(shot_id,style) DO UPDATE SET revision=excluded.revision,slots_json=excluded.slots_json""",
                 (shot_id, style, revision + 1, json.dumps(slots, sort_keys=True)))
    return True


def previous(shot):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM shot WHERE episode_id=? AND seq<? ORDER BY seq DESC LIMIT 1",
                            (shot["episode_id"], shot["seq"])).fetchone()


def snapshot(conn, shot_id, revision):
    conn.execute("""INSERT INTO shot_cut_history(shot_id,revision,adopted_json,trim_in_ms,trim_out_ms,transition)
                 SELECT id,revision,adopted_video_json,trim_in_ms,trim_out_ms,transition
                 FROM shot WHERE id=? AND revision=?""", (shot_id, revision))


def cut_history(shot_id, version=None):
    with get_conn() as conn:
        query = """SELECT id,revision,saved_at,trim_in_ms,trim_out_ms,transition,adopted_json
                   FROM shot_cut_history WHERE shot_id=?"""
        rows = (conn.execute(query + " ORDER BY revision DESC LIMIT 50", (shot_id,)) if version is None
                else conn.execute(query + " AND id=?", (shot_id, version)))
        results = []
        for row in rows:
            data = dict(row)
            selected = json.loads(data.pop("adopted_json") or "null")
            data["selection"] = ({k: selected[k] for k in ("job_id", "artifact_index", "artifact_version", "review_id")}
                                 if selected else None)
            results.append(data)
        return results
