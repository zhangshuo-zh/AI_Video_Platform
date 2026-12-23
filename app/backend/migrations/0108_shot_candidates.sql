-- 单镜取笛状态图与选片前快照。作业删除后保留原凭据，禁止悄悄改用其他版本。
CREATE TABLE shot_flute_board (
    shot_id INTEGER NOT NULL REFERENCES shot(id) ON DELETE CASCADE,
    style TEXT NOT NULL CHECK (style IN ('cg','film','cel','ink')),
    revision INTEGER NOT NULL CHECK(revision > 0),
    slots_json TEXT NOT NULL CHECK(json_valid(slots_json)),
    PRIMARY KEY(shot_id,style)
);

CREATE TABLE shot_cut_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shot_id INTEGER NOT NULL REFERENCES shot(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    adopted_json TEXT CHECK(adopted_json IS NULL OR json_valid(adopted_json)),
    trim_in_ms INTEGER NOT NULL,
    trim_out_ms INTEGER NOT NULL,
    transition TEXT NOT NULL,
    saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(shot_id,revision)
);
