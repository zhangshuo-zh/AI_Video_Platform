-- 单集共享一份多镜头关键帧设计。保存镜头版本和格号，覆盖许可只在单次导入生效。
ALTER TABLE episode ADD COLUMN keyframe_guide TEXT NOT NULL DEFAULT '{}'
    CHECK(json_valid(keyframe_guide));
