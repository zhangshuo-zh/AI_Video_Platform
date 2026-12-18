-- NULL 延续最新成功规则。作业删除时保留选择凭据，禁止自动改用试拍。
ALTER TABLE shot ADD COLUMN adopted_video_json TEXT
    CHECK (adopted_video_json IS NULL OR json_valid(adopted_video_json));
