-- 只记录本次发现的来源标识和版本，历史记录缺少版本时需重新扫描。
ALTER TABLE consistency_issue ADD COLUMN evidence_json TEXT NOT NULL DEFAULT '{}';
