-- Standalone prop standards, independent of training candidates and their private source list.
CREATE TABLE training_prop_atlas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    proof TEXT NOT NULL,
    package BLOB NOT NULL CHECK (length(package) BETWEEN 1 AND 4194304),
    version INTEGER NOT NULL DEFAULT 1,
    approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0, 1)),
    actor INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (asset_id,proof)
);
