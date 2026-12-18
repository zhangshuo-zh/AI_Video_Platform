CREATE TABLE IF NOT EXISTS storage_record (
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    archive TEXT,
    proof TEXT,
    actor INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(job_id, name)
);
CREATE TABLE IF NOT EXISTS training_review (
    job_id INTEGER PRIMARY KEY REFERENCES job(id) ON DELETE CASCADE,
    digest TEXT NOT NULL,
    name TEXT NOT NULL,
    actor INTEGER NOT NULL,
    comparison_job_id INTEGER NOT NULL REFERENCES job(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_training_review_job ON training_review(job_id);
CREATE INDEX IF NOT EXISTS idx_training_review_comparison ON training_review(comparison_job_id);
