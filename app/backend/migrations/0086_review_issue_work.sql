-- 同一个问题的派发、撤销、复核与重新打开各保留一份快照。
-- 作业编号留作历史凭据。回看和复核必须另核项目、集、镜头、版本与可见性。
CREATE TABLE review_issue_work (
    issue_id INTEGER NOT NULL REFERENCES review_issue(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision > 1),
    action TEXT NOT NULL CHECK(action IN ('dispatch','cancel_dispatch','verify','reopen')),
    targets_json TEXT NOT NULL CHECK(json_valid(targets_json)),
    verification_job_id INTEGER,
    verification_base_version TEXT,
    actor_id INTEGER REFERENCES app_user(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (issue_id, revision),
    CHECK((action = 'verify' AND verification_job_id > 0 AND verification_job_id IS NOT NULL
               AND verification_base_version IS NOT NULL AND length(verification_base_version) = 16)
       OR (action <> 'verify' AND verification_job_id IS NULL AND verification_base_version IS NULL))
);
