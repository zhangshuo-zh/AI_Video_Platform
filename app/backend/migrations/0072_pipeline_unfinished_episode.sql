-- 暂停仍占用这一集；结束或取消后允许新开，重开旧运行也受同一约束。
CREATE UNIQUE INDEX uq_pipeline_run_unfinished_episode
    ON pipeline_run(project_id, episode_id)
    WHERE cancelled = 0 AND finished_at IS NULL;
