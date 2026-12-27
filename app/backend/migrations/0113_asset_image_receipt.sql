-- Each accepted copy has its own path. Candidate reuse is still keyed by job and target group.
CREATE TABLE asset_image_receipt (
    path TEXT PRIMARY KEY NOT NULL,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    variant_id INTEGER REFERENCES asset_variant(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    artifact_index INTEGER NOT NULL CHECK (artifact_index >= 0)
);
CREATE INDEX idx_asset_image_receipt_asset ON asset_image_receipt(asset_id);
CREATE INDEX idx_asset_image_receipt_variant ON asset_image_receipt(variant_id);
CREATE INDEX idx_asset_image_receipt_job ON asset_image_receipt(job_id);
