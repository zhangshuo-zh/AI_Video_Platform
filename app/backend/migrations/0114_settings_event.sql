-- 系统设置仅留操作类别和对象标识。口令、变量值、路径、请求体均不进入此表。
CREATE TABLE settings_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX idx_settings_event_action ON settings_event(action, id DESC);
