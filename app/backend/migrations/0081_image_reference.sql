-- 只保存用于筛选的路径尾部，命中后按来源主键复查完整 JSON。NULL 表示清单损坏。
CREATE TABLE image_reference (
    source TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    path_tail TEXT,
    UNIQUE(source, source_id, path_tail)
);
CREATE INDEX ix_image_reference_tail ON image_reference(path_tail, source, source_id);
CREATE INDEX ix_shot_first_image ON shot(first_frame_image);
CREATE INDEX ix_shot_last_image ON shot(last_frame_image);

-- 同一份投影用于历史回填、写入同步和候选复核。过滤 source_id 时按来源表主键取一行。
CREATE VIEW image_reference_source(source, source_id, path) AS
SELECT 'asset', a.id, entry.value
FROM asset a, json_each(CASE WHEN json_valid(a.ref_images)
    THEN CASE WHEN json_type(a.ref_images) = 'array' THEN a.ref_images ELSE '[null]' END
    ELSE '[null]' END) entry
WHERE entry.type IN ('text', 'null')
UNION ALL
SELECT 'asset_variant', a.id, entry.value
FROM asset_variant a, json_each(CASE WHEN json_valid(a.ref_images)
    THEN CASE WHEN json_type(a.ref_images) = 'array' THEN a.ref_images ELSE '[null]' END
    ELSE '[null]' END) entry
WHERE entry.type IN ('text', 'null')
UNION ALL
SELECT 'job', j.id, p.atom
FROM job j, json_tree(CASE WHEN json_valid(j.params_json) THEN j.params_json END) p
WHERE p.type = 'text'
UNION ALL
SELECT 'job', j.id, r.atom
FROM job j, json_tree(CASE WHEN json_valid(j.resources_json) THEN j.resources_json END) r
WHERE j.capability = 'video' AND j.status = 'succeeded'
  AND r.key IN ('image', 'last_frame_image') AND r.type = 'text'
UNION ALL
SELECT 'asset_generation_step', s.id, p.atom
FROM asset_generation_step s, json_tree(CASE WHEN json_valid(s.request_json) THEN s.request_json END, '$.params') p
WHERE s.status IN ('pending', 'failed') AND s.job_id IS NULL AND p.type = 'text';

INSERT INTO image_reference(source, source_id, path_tail)
SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
WHERE source IN ('asset', 'asset_variant') OR instr(path, '/') > 0;

CREATE TRIGGER image_ref_asset_insert AFTER INSERT ON asset
BEGIN
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset' AND source_id = NEW.id;
END;

CREATE TRIGGER image_ref_asset_update AFTER UPDATE OF ref_images ON asset
WHEN OLD.ref_images IS NOT NEW.ref_images
BEGIN
    DELETE FROM image_reference WHERE source = 'asset' AND source_id = OLD.id;
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset' AND source_id = NEW.id;
END;

CREATE TRIGGER image_ref_asset_delete AFTER DELETE ON asset
BEGIN
    DELETE FROM image_reference WHERE source = 'asset' AND source_id = OLD.id;
END;

CREATE TRIGGER image_ref_asset_variant_insert AFTER INSERT ON asset_variant
BEGIN
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset_variant' AND source_id = NEW.id;
END;

CREATE TRIGGER image_ref_asset_variant_update AFTER UPDATE OF ref_images ON asset_variant
WHEN OLD.ref_images IS NOT NEW.ref_images
BEGIN
    DELETE FROM image_reference WHERE source = 'asset_variant' AND source_id = OLD.id;
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset_variant' AND source_id = NEW.id;
END;

CREATE TRIGGER image_ref_asset_variant_delete AFTER DELETE ON asset_variant
BEGIN
    DELETE FROM image_reference WHERE source = 'asset_variant' AND source_id = OLD.id;
END;

CREATE TRIGGER image_ref_job_insert AFTER INSERT ON job
BEGIN
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'job' AND source_id = NEW.id AND instr(path, '/') > 0;
END;

CREATE TRIGGER image_ref_job_update AFTER UPDATE OF params_json, resources_json, status, capability ON job
WHEN OLD.params_json IS NOT NEW.params_json OR OLD.resources_json IS NOT NEW.resources_json OR OLD.status IS NOT NEW.status OR OLD.capability IS NOT NEW.capability
BEGIN
    DELETE FROM image_reference WHERE source = 'job' AND source_id = OLD.id;
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'job' AND source_id = NEW.id AND instr(path, '/') > 0;
END;

CREATE TRIGGER image_ref_job_delete AFTER DELETE ON job
BEGIN
    DELETE FROM image_reference WHERE source = 'job' AND source_id = OLD.id;
END;

CREATE TRIGGER image_ref_asset_generation_step_insert AFTER INSERT ON asset_generation_step
BEGIN
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset_generation_step' AND source_id = NEW.id AND instr(path, '/') > 0;
END;

CREATE TRIGGER image_ref_asset_generation_step_update AFTER UPDATE OF request_json, status, job_id ON asset_generation_step
WHEN OLD.request_json IS NOT NEW.request_json OR OLD.status IS NOT NEW.status OR OLD.job_id IS NOT NEW.job_id
BEGIN
    DELETE FROM image_reference WHERE source = 'asset_generation_step' AND source_id = OLD.id;
    INSERT INTO image_reference(source, source_id, path_tail)
    SELECT DISTINCT source, source_id, substr(path, -48) FROM image_reference_source
    WHERE source = 'asset_generation_step' AND source_id = NEW.id AND instr(path, '/') > 0;
END;

CREATE TRIGGER image_ref_asset_generation_step_delete AFTER DELETE ON asset_generation_step
BEGIN
    DELETE FROM image_reference WHERE source = 'asset_generation_step' AND source_id = OLD.id;
END;
