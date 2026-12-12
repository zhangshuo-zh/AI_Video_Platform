"""对口型输入的项目归属与已完成作业清单。"""


def manifest(conn, project_id: int, job_id: str):
    return conn.execute(
        "SELECT result_paths_json FROM job WHERE id = ? AND project_id = ? AND status = 'succeeded'",
        (job_id, project_id),
    ).fetchone()


def ready_audio(conn, project_id: int, path: str):
    return conn.execute(
        "SELECT 1 FROM audio_clip WHERE project_id = ? AND path = ? AND status = 'ready'",
        (project_id, path),
    ).fetchone()


def project_asset(conn, project_id: int, asset_id: str):
    return conn.execute(
        "SELECT 1 FROM asset WHERE id = ? AND project_id = ?", (asset_id, project_id)
    ).fetchone()


def audio_clip(conn, project_id: int, clip_id: str):
    return conn.execute(
        "SELECT path FROM audio_clip WHERE id = ? AND project_id = ? AND status = 'ready'",
        (clip_id, project_id),
    ).fetchone()
