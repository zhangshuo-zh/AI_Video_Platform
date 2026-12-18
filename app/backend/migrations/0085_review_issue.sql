-- 画面问题随项目移除。解决问题与正式签字是独立操作。
CREATE TABLE review_issue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    base_version TEXT NOT NULL CHECK(length(base_version) = 16),
    artifact_index INTEGER NOT NULL CHECK(artifact_index >= 0),
    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
    end_ms INTEGER CHECK(end_ms > start_ms),
    x REAL NOT NULL CHECK(x BETWEEN 0 AND 1),
    y REAL NOT NULL CHECK(y BETWEEN 0 AND 1),
    note TEXT NOT NULL CHECK(length(trim(note)) BETWEEN 1 AND 500),
    source_issue_id INTEGER REFERENCES review_issue(id) ON DELETE SET NULL,
    created_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    assignee_id INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    resolved_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    resolved_at TEXT,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0)
);
CREATE INDEX idx_review_issue_job ON review_issue(job_id, base_version, artifact_index);
CREATE INDEX idx_review_issue_project ON review_issue(project_id);
