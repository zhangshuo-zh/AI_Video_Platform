-- 按产物清单顺序保存签字时每个文件的完整 SHA-256。旧签字保留，禁止事后补签。
ALTER TABLE review_item ADD COLUMN artifact_sha256_json TEXT;
