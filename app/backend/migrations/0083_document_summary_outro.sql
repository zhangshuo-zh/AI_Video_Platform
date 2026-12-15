-- 0083：文档新增故事简介（summary）与文末互动引子（outro）

ALTER TABLE document ADD COLUMN summary TEXT NOT NULL DEFAULT '';
ALTER TABLE document ADD COLUMN outro TEXT NOT NULL DEFAULT '';
