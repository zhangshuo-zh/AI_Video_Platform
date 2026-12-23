-- Project-local hand checks may originate before the first composition.
CREATE TABLE hand_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 100),
    digest TEXT NOT NULL CHECK(length(digest)=64),
    source BLOB NOT NULL CHECK(length(source) BETWEEN 1 AND 6291456),
    focus BLOB CHECK(length(focus) BETWEEN 1 AND 2097152),
    proposal BLOB CHECK(length(proposal) BETWEEN 1 AND 6291456),
    report TEXT NOT NULL CHECK(json_valid(report)),
    created_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(project_id,digest)
);
