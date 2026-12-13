-- 0082：文本抽取去重键纳入额外要求（instruction_hash），避免改了额外要求却命中旧缓存

ALTER TABLE extraction_run ADD COLUMN instruction TEXT NOT NULL DEFAULT '';
ALTER TABLE extraction_run ADD COLUMN instruction_hash TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_extraction_dedupe_v2
    ON extraction_run(doc_id, content_hash, model_code, prompt_version, instruction_hash, created_at);
