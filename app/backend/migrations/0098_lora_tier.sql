ALTER TABLE training_review ADD COLUMN tier TEXT NOT NULL DEFAULT 'trial' CHECK(tier IN ('trial','release'));
ALTER TABLE training_review ADD COLUMN release_job_id INTEGER REFERENCES job(id);
ALTER TABLE training_review ADD COLUMN released_by INTEGER;
ALTER TABLE training_review ADD COLUMN released_at TEXT;
CREATE INDEX idx_training_review_release ON training_review(release_job_id);
CREATE INDEX idx_training_review_name ON training_review(name COLLATE NOCASE);
