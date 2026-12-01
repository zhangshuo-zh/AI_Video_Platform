-- Hot monitor: fetch the latest populated samples in id order using a partial index.
CREATE INDEX IF NOT EXISTS idx_job_resource_samples ON job(status, id DESC)
    WHERE status = 'succeeded' AND resources_json IS NOT NULL AND resources_json NOT IN ('{}', '');
