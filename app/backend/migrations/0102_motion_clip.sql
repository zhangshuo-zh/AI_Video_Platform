-- Per-project frame ranges. Source video stays in the original job.
CREATE TABLE motion_clip (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    shot_id INTEGER NOT NULL REFERENCES shot(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    artifact_index INTEGER NOT NULL CHECK(artifact_index>=0),
    artifact_version TEXT NOT NULL,
    source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64),
    start_frame INTEGER NOT NULL CHECK(start_frame>=0),
    end_frame INTEGER NOT NULL CHECK(end_frame>start_frame),
    fps_num INTEGER NOT NULL CHECK(fps_num>0),
    fps_den INTEGER NOT NULL CHECK(fps_den>0),
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN ('timing','review','avoid')),
    actor INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(job_id,artifact_index,source_sha256,start_frame,end_frame,code,purpose,label)
);
CREATE INDEX motion_clip_project ON motion_clip(project_id,id DESC);
