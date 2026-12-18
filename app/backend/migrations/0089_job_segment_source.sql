-- 片段作业只挂集。整镜候选只在替换确认后产生，费用按此来源归集。
ALTER TABLE job ADD COLUMN segment_source_json TEXT
    CHECK(segment_source_json IS NULL OR
          (json_valid(segment_source_json) AND json_type(segment_source_json)='object'
           AND shot_id IS NULL AND capability='video'));
CREATE INDEX idx_job_segment_source ON job(episode_id, json_extract(segment_source_json, '$.job_id'))
    WHERE segment_source_json IS NOT NULL;
