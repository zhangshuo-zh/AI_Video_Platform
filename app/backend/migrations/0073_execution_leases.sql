ALTER TABLE agent_step ADD COLUMN execution_token TEXT;
ALTER TABLE agent_step ADD COLUMN lease_until INTEGER;
ALTER TABLE season_item ADD COLUMN reservation_token TEXT;
ALTER TABLE season_item ADD COLUMN reserved_until INTEGER;
