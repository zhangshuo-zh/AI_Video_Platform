-- 保存可复用的组合规则。执行参数和输入快照仍归原作业所有。
CREATE TABLE shot_workflow (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    name TEXT NOT NULL COLLATE NOCASE,
    revision INTEGER NOT NULL DEFAULT 1,
    definition_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(project_id, name)
);
