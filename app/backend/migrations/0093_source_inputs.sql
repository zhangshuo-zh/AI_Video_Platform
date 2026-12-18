-- 历史作业没有输入凭据，不按今天的镜头设置倒填。重试继承输入，不继承人工处理。
ALTER TABLE job ADD COLUMN source_inputs_json TEXT
    CHECK (source_inputs_json IS NULL OR json_valid(source_inputs_json));
ALTER TABLE job ADD COLUMN source_action_json TEXT
    CHECK (source_action_json IS NULL OR json_valid(source_action_json));
