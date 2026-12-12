"""执行输入的项目归属与提交时的关联、商用许可查询。"""
from db import get_conn


def job_project_of(job_id: int) -> int | None:
    with get_conn() as conn:
        row = conn.execute("SELECT project_id FROM job WHERE id = ?",
                           (job_id,)).fetchone()
    return row["project_id"] if row is not None else None


def asset_project_of(asset_id: int) -> tuple[bool, int | None]:
    with get_conn() as conn:
        row = conn.execute("SELECT project_id FROM asset WHERE id = ?",
                           (asset_id,)).fetchone()
    if row is None:
        return False, None
    return True, row["project_id"]


def job_links(episode_id: int | None, shot_id: int | None):
    with get_conn() as conn:
        episode = shot = None
        if episode_id is not None:
            episode = conn.execute("SELECT project_id FROM episode WHERE id = ?", (episode_id,)).fetchone()
        if shot_id is not None:
            shot = conn.execute(
                """SELECT e.project_id, e.id AS episode_id FROM shot s
                     JOIN episode e ON e.id = s.episode_id WHERE s.id = ?""",
                (shot_id,)).fetchone()
        return episode, shot


def commercial_licenses(project_id: int, capability: str, mode: str, names: set[str]):
    with get_conn() as conn:
        project = conn.execute("SELECT commercial_mode FROM project WHERE id = ?", (project_id,)).fetchone()
        if project is None or project["commercial_mode"] != 1:
            return None
        placeholders = ",".join("?" for _ in names)
        collation = "COLLATE NOCASE" if mode == "cloud" else ""
        return conn.execute(
            f"""SELECT model_code, artifact_path, remote_model_id, license_type, license_review_status
                FROM model_registration WHERE capability = ? AND backend = ?
                  AND provider {collation} IN ({placeholders})""", (capability, mode, *names)
        ).fetchall()
