-- A reference to existing project media. Empty means automatic.
ALTER TABLE project ADD COLUMN cover_path TEXT NOT NULL DEFAULT '';
ALTER TABLE project ADD COLUMN cover_revision INTEGER NOT NULL DEFAULT 0;
