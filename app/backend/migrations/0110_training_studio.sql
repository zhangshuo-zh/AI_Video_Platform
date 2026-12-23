-- 0 preserves the legacy final adapter and its existing evidence keys.
CREATE TABLE training_review_version (
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    checkpoint_step INTEGER NOT NULL DEFAULT 0 CHECK(checkpoint_step BETWEEN 0 AND 4999),
    digest TEXT NOT NULL,
    name TEXT NOT NULL,
    actor INTEGER NOT NULL,
    comparison_job_id INTEGER NOT NULL REFERENCES job(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    tier TEXT NOT NULL DEFAULT 'trial' CHECK(tier IN ('trial','release')),
    release_job_id INTEGER REFERENCES job(id),
    released_by INTEGER,
    released_at TEXT,
    PRIMARY KEY(job_id, checkpoint_step)
);
INSERT INTO training_review_version
    (job_id,digest,name,actor,comparison_job_id,created_at,tier,release_job_id,released_by,released_at)
    SELECT job_id,digest,name,actor,comparison_job_id,created_at,tier,release_job_id,released_by,released_at
    FROM training_review;
DROP TABLE training_review;
ALTER TABLE training_review_version RENAME TO training_review;
CREATE INDEX idx_training_review_job ON training_review(job_id);
CREATE INDEX idx_training_review_comparison ON training_review(comparison_job_id);
CREATE INDEX idx_training_review_release ON training_review(release_job_id);
CREATE INDEX idx_training_review_name ON training_review(name COLLATE NOCASE);

CREATE TABLE training_dataset (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    actor INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    recipe TEXT NOT NULL CHECK(json_valid(recipe))
);
CREATE INDEX idx_training_dataset_owner ON training_dataset(project_id,actor,id);
