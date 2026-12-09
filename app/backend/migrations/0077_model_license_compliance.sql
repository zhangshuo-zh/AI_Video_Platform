ALTER TABLE project ADD COLUMN commercial_mode INTEGER NOT NULL DEFAULT 0
    CHECK (commercial_mode IN (0, 1));

ALTER TABLE model_registration ADD COLUMN license_type TEXT NOT NULL DEFAULT 'unknown'
    CHECK (license_type IN ('unknown', 'apache2', 'mit', 'commercial_ok', 'comm_under_5m',
                            'research_only', 'non_commercial'));
ALTER TABLE model_registration ADD COLUMN license_source TEXT NOT NULL DEFAULT '';
ALTER TABLE model_registration ADD COLUMN license_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE model_registration ADD COLUMN license_review_status TEXT NOT NULL DEFAULT 'unverified'
    CHECK (license_review_status IN ('unverified', 'approved', 'restricted'));
