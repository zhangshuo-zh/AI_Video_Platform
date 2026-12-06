ALTER TABLE engine_instance ADD COLUMN cloud_provider TEXT NOT NULL DEFAULT 'manual';
ALTER TABLE engine_instance ADD COLUMN gpu_name TEXT NOT NULL DEFAULT '';
ALTER TABLE engine_instance ADD COLUMN vram_gb INTEGER;
ALTER TABLE engine_instance ADD COLUMN hourly_price_micros INTEGER;
ALTER TABLE engine_instance ADD COLUMN currency TEXT NOT NULL DEFAULT 'CNY';
ALTER TABLE engine_instance ADD COLUMN external_instance_id TEXT NOT NULL DEFAULT '';
ALTER TABLE engine_instance ADD COLUMN idle_stop_minutes INTEGER;
