CREATE TABLE training_supplement (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    slot TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    job_id INTEGER UNIQUE REFERENCES job(id) ON DELETE SET NULL,
    ref TEXT UNIQUE,
    proof TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
    actor INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    inspected_json TEXT,
    reviewer INTEGER,
    reviewed_at TEXT,
    note TEXT NOT NULL DEFAULT '',
    CHECK(status <> 'approved' OR (ref IS NOT NULL AND proof IS NOT NULL AND reviewer IS NOT NULL))
);
CREATE INDEX idx_training_supplement_asset ON training_supplement(asset_id);
CREATE UNIQUE INDEX idx_training_slot ON training_supplement(asset_id,slot) WHERE status <> 'rejected';
