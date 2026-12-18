-- 每个成片版本只保留最近一次完成的技术检查。确认不修改成片文件、作业或正式签字。
CREATE TABLE IF NOT EXISTS composition_quality (
    composition_id INTEGER PRIMARY KEY REFERENCES composition(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    snapshot TEXT NOT NULL,
    output_sha256 TEXT NOT NULL,
    checked_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    checked_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    errors INTEGER NOT NULL CHECK(errors >= 0),
    warnings INTEGER NOT NULL CHECK(warnings >= 0),
    report_json TEXT NOT NULL CHECK(json_valid(report_json)),
    confirmed_at TEXT,
    confirmed_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    reason TEXT
);
