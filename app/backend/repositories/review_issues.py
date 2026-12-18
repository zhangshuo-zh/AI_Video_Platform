"""画面问题、处理状态与返工记录。写入不改变审核签字。"""
import json

from db import get_conn


def assignees(project_id: int) -> dict[int, str]:
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT id, display_name FROM app_user
            WHERE is_active=1 AND id IN (
                SELECT owner_id FROM project WHERE id=?
                UNION SELECT user_id FROM project_member WHERE project_id=?
            ) ORDER BY display_name, id""", (project_id, project_id))
        return {r["id"]: r["display_name"] for r in rows}


def _entries(project_id: int, job_id: int | None, *, episode_id: int | None = None,
             issue_id: int | None = None) -> list[dict]:
    # 指派等一般操作可推进 revision，返工状态只认本问题最后一次返工操作。
    where = ["i.project_id = ?", "j.project_id = i.project_id"]
    params = [project_id]
    for col, value in (("i.job_id", job_id), ("j.episode_id", episode_id), ("i.id", issue_id)):
        if value is not None:
            where.append(f"{col} = ?")
            params.append(value)
    with get_conn() as conn:
        rows = conn.execute(f"""
            SELECT i.*, c.display_name AS creator, a.display_name AS assignee,
                   r.display_name AS resolver, w.verification_job_id AS verified_job_id,
                   CASE WHEN w.action <> 'cancel_dispatch' THEN w.targets_json END AS targets_json
            FROM review_issue i
            JOIN job j ON j.id=i.job_id
            LEFT JOIN app_user c ON c.id=i.created_by
            LEFT JOIN app_user a ON a.id=i.assignee_id
            LEFT JOIN app_user r ON r.id=i.resolved_by
            LEFT JOIN review_issue_work w ON w.issue_id=i.id AND w.revision=(
                SELECT MAX(v.revision) FROM review_issue_work v WHERE v.issue_id=i.id)
            WHERE {' AND '.join(where)}
            ORDER BY i.resolved_at IS NOT NULL, i.job_id DESC, i.start_ms, i.id""", params)
        return [dict(row, dispatched=row["targets_json"] is not None) for row in rows]


def entries(job) -> list[dict]:
    rows = _entries(job["project_id"], job["id"])
    for item in rows:
        item.pop("project_id")
        item.pop("targets_json")
    return rows


def episode_entries(project_id: int, episode_id: int, job_id: int | None, issue_id: int | None) -> list[dict]:
    return _entries(project_id, job_id, episode_id=episode_id, issue_id=issue_id)


def last_targets(issue_id: int) -> list[dict]:
    with get_conn() as conn:
        row = conn.execute("""
            SELECT targets_json FROM review_issue_work WHERE issue_id=?
            ORDER BY revision DESC LIMIT 1""", (issue_id,)).fetchone()
    return json.loads(row["targets_json"]) if row else []


def record_work(issue_id: int, revision: int, action: str, uid: int, targets: list[dict],
                *, verification_job_id: int | None = None, verification_base_version: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO review_issue_work(issue_id, revision, action, actor_id, targets_json,
                                          verification_job_id, verification_base_version)
            VALUES (?,?,?,?,?,?,?)""",
            (issue_id, revision, action, uid, json.dumps(targets, ensure_ascii=False),
             verification_job_id, verification_base_version))


def create(job, data: dict, uid: int) -> int:
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO review_issue(project_id,job_id,base_version,artifact_index,start_ms,
                end_ms,x,y,note,assignee_id,source_issue_id,created_by)
            VALUES (:project_id,:job_id,:base_version,:artifact_index,:start_ms,:end_ms,
                :x,:y,:note,:assignee_id,:source_issue_id,:uid)""",
                     {**data, "job_id": job["id"], "project_id": job["project_id"], "uid": uid})
        assert cur.lastrowid is not None
        return cur.lastrowid


def update(job_id: int, issue_id: int, revision: int, *, action: str,
           assignee_id: int | None, uid: int) -> bool:
    with get_conn() as conn:
        return conn.execute("""
            UPDATE review_issue SET revision=revision+1,
                assignee_id=CASE WHEN :action='assign' THEN :assignee ELSE assignee_id END,
                resolved_by=CASE WHEN :action IN ('resolve','verify') THEN :uid
                                 WHEN :action='reopen' THEN NULL ELSE resolved_by END,
                resolved_at=CASE WHEN :action IN ('resolve','verify') THEN datetime('now','localtime')
                                 WHEN :action='reopen' THEN NULL ELSE resolved_at END
            WHERE job_id=:job AND id=:id AND revision=:revision""",
            {"action": action, "assignee": assignee_id, "uid": uid,
             "job": job_id, "id": issue_id, "revision": revision}).rowcount == 1
