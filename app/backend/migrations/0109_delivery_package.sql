-- 交付批次独立于合成版本。同集可多次交付不同规格，封包后不改写旧清单。
CREATE TABLE delivery_package (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    episode_id INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    composition_id INTEGER NOT NULL REFERENCES composition(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision>0),
    request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)=64),
    archive_key TEXT NOT NULL UNIQUE CHECK(length(archive_key)=32),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    bytes INTEGER NOT NULL CHECK(bytes>0),
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    manifest_json TEXT NOT NULL CHECK(json_valid(manifest_json)),
    UNIQUE(episode_id, revision)
);
CREATE INDEX idx_delivery_project ON delivery_package(project_id,episode_id);
CREATE INDEX idx_delivery_source ON delivery_package(composition_id);
