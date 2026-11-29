-- 项目级题材风格与补充备注，确保随机角色符合项目世界观与人物审美。
ALTER TABLE project ADD COLUMN genre_style TEXT NOT NULL DEFAULT 'anime_fantasy';
ALTER TABLE project ADD COLUMN style_notes TEXT NOT NULL DEFAULT '';
