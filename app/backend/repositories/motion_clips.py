"""按项目保存对原视频的选段引用，不复制媒体。"""
from db import get_conn


def save(project_id, shot_id, actor, clip, info):
    keys = (clip.job_id, clip.artifact_index, clip.source_sha256, clip.start_frame, clip.end_frame,
            clip.code, clip.purpose, clip.label)
    with get_conn() as db:
        db.execute("""INSERT INTO motion_clip
            (job_id,artifact_index,source_sha256,start_frame,end_frame,code,purpose,label,project_id,shot_id,
             actor,artifact_version,fps_num,fps_den) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT DO NOTHING""", (*keys, project_id, shot_id, actor, clip.expected_artifact_version,
                                        info.fps.numerator, info.fps.denominator))
        return db.execute("""SELECT id FROM motion_clip WHERE job_id=? AND artifact_index=? AND source_sha256=?
            AND start_frame=? AND end_frame=? AND code=? AND purpose=? AND label=? AND project_id=?""",
                          (*keys, project_id)).fetchone()["id"]


def page(project_id, before, code):
    with get_conn() as db:
        return db.execute("""SELECT id,code,label,purpose,shot_id,job_id,start_frame,end_frame,fps_num,fps_den
            FROM motion_clip WHERE project_id=? AND id<? AND (?='' OR code=?) ORDER BY id DESC LIMIT 31""",
                          (project_id, before, code, code)).fetchall()


def get(project_id, clip_id):
    with get_conn() as db:
        return db.execute("""SELECT m.*,j.result_paths_json,j.status FROM motion_clip m
            JOIN job j ON j.id=m.job_id AND j.project_id=m.project_id AND j.shot_id=m.shot_id
            WHERE m.project_id=? AND m.id=?""", (project_id, clip_id)).fetchone()


def remove(project_id, clip_id):
    with get_conn() as db:
        return db.execute("DELETE FROM motion_clip WHERE project_id=? AND id=?", (project_id, clip_id)).rowcount
