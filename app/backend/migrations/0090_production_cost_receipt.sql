-- 外部推理回执独立登记，导入成片素材本身不再收取生成费用。
CREATE TABLE production_cost_receipt (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    episode_id INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    shot_id INTEGER REFERENCES shot(id) ON DELETE SET NULL,
    original_seq INTEGER NOT NULL CHECK(original_seq>0),
    prompt_id TEXT NOT NULL,
    take TEXT NOT NULL,
    is_retake INTEGER NOT NULL CHECK(is_retake IN (0,1)),
    currency TEXT NOT NULL CHECK(length(currency)=3),
    hourly_micros INTEGER NOT NULL CHECK(hourly_micros>=0),
    execution_us INTEGER NOT NULL CHECK(execution_us>0),
    wait_us INTEGER CHECK(wait_us>=0),
    transfer_us INTEGER CHECK(transfer_us>=0),
    submitted TEXT NOT NULL,
    finished TEXT NOT NULL,
    job_id INTEGER REFERENCES job(id) ON DELETE SET NULL,
    unused INTEGER NOT NULL DEFAULT 0 CHECK(unused IN (0,1)),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
    updated_by INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(project_id,prompt_id)
);
CREATE INDEX idx_production_cost_episode ON production_cost_receipt(episode_id,shot_id);
CREATE INDEX idx_production_cost_job ON production_cost_receipt(job_id) WHERE job_id IS NOT NULL;
