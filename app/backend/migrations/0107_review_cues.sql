-- 图像仍按归一化位置定位。视频可只记录时间，工作混音只记录试听版本，不覆盖产物签字。
ALTER TABLE review_issue ADD COLUMN subject TEXT NOT NULL DEFAULT 'picture'
    CHECK (subject IN ('picture','sound','sync','timing'));
ALTER TABLE review_issue ADD COLUMN mix_revision TEXT
    CHECK (mix_revision IS NULL OR (length(mix_revision)=64 AND subject IN ('sound','sync')));
