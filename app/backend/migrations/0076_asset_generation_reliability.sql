ALTER TABLE asset ADD COLUMN consistency_prompt_en_source TEXT;

CREATE TABLE asset_generation_batch (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    variant_id INTEGER REFERENCES asset_variant(id) ON DELETE CASCADE,
    created_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    request_key TEXT NOT NULL,
    request_json TEXT NOT NULL,
    UNIQUE (project_id, request_key)
);

CREATE INDEX ix_asset_generation_batch_asset ON asset_generation_batch(project_id, asset_id, id);

CREATE TABLE asset_generation_step (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES asset_generation_batch(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    purpose TEXT NOT NULL,
    label TEXT NOT NULL,
    depends_on_first INTEGER NOT NULL CHECK (depends_on_first IN (0, 1)),
    request_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed', 'imported', 'superseded')),
    job_id INTEGER,
    imported_path TEXT,
    error TEXT NOT NULL DEFAULT '',
    UNIQUE (batch_id, position)
);

CREATE INDEX ix_asset_generation_step_pending ON asset_generation_step(status, id);
CREATE INDEX ix_asset_generation_step_imported_path ON asset_generation_step(imported_path);
