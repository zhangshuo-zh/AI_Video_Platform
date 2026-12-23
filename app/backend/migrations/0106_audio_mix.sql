-- 已有素材保留原混音。仅修改工作版，已冻结的成片继续使用原快照。
ALTER TABLE audio_clip ADD COLUMN mix_enabled INTEGER NOT NULL DEFAULT 1 CHECK (mix_enabled IN (0, 1));
ALTER TABLE audio_clip ADD COLUMN offset_ms INTEGER NOT NULL DEFAULT 0 CHECK (offset_ms BETWEEN 0 AND 3600000);
ALTER TABLE audio_clip ADD COLUMN clip_gain_db REAL NOT NULL DEFAULT 0 CHECK (clip_gain_db BETWEEN -60 AND 12);
ALTER TABLE audio_clip ADD COLUMN mix_revision INTEGER NOT NULL DEFAULT 0 CHECK (mix_revision >= 0);
