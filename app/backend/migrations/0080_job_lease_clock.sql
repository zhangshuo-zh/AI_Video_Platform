-- 同一次开机内用单调时钟。旧版只写 lease_until，快照不匹配时回退。
ALTER TABLE job ADD COLUMN lease_boot_id TEXT;
ALTER TABLE job ADD COLUMN lease_deadline REAL;
ALTER TABLE job ADD COLUMN lease_wall_snapshot TEXT;
