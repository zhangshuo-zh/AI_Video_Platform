-- 一个镜头可同时处理多条意见。作业只指向发起本次生成的那条问题和当时的修订。
ALTER TABLE job ADD COLUMN rework_issue_id INTEGER REFERENCES review_issue(id) ON DELETE SET NULL;
ALTER TABLE job ADD COLUMN rework_issue_revision INTEGER CHECK(rework_issue_revision > 0);
CREATE INDEX idx_job_rework_issue ON job(rework_issue_id) WHERE rework_issue_id IS NOT NULL;
