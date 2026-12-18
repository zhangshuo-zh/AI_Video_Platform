-- 旧项目默认交付正式成片。预演仍可单独审核、导出。
ALTER TABLE project ADD COLUMN delivery_mode TEXT NOT NULL DEFAULT 'standard'
    CHECK (delivery_mode IN ('standard', 'animatic'));
