-- 质检样本冻结证据与独立人工判据。同一版同组对象的同一检查项只入库一次。
CREATE TABLE visual_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    composition_id INTEGER NOT NULL REFERENCES composition(id) ON DELETE CASCADE,
    pair TEXT NOT NULL,
    asset_id INTEGER NOT NULL,
    code TEXT NOT NULL CHECK (code IN ('face','outfit','prop')),
    category TEXT NOT NULL CHECK (category IN ('general','wardrobe','identity','damage','occlusion')),
    truth TEXT NOT NULL CHECK (truth IN ('risk','clear','unclear')),
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
    created_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(composition_id, pair, asset_id, code)
);
