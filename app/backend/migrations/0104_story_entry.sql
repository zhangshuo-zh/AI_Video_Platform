-- Keep the author's record when a referenced shot, document or asset disappears.
CREATE TABLE story_entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('world','relation','event')),
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    concern TEXT NOT NULL DEFAULT '',
    story_order INTEGER NOT NULL DEFAULT 0,
    time_label TEXT NOT NULL DEFAULT '',
    rule_id INTEGER,
    episode_id INTEGER,
    shot_id INTEGER,
    document_id INTEGER,
    asset_ids_json TEXT NOT NULL DEFAULT '[]',
    basis_json TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX story_project_kind ON story_entry(project_id, kind, story_order, id);
CREATE INDEX story_project_rule ON story_entry(project_id, rule_id);
