ALTER TABLE asset ADD COLUMN image_lineage_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE asset ADD COLUMN prop_dimensions_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE asset_variant ADD COLUMN image_lineage_json TEXT NOT NULL DEFAULT '{}';

-- 并行批次可能先完成衍生图。保留首图入槽时的摘要，供后续步骤使用。
ALTER TABLE asset_generation_step ADD COLUMN imported_sha256 TEXT;
