-- 提交时冻结成功样本和预估，实际回执与账单仍以原列为准。
ALTER TABLE job ADD COLUMN forecast_json TEXT
    CHECK (forecast_json IS NULL OR json_valid(forecast_json));
