-- Telemetry is deleted after 7 days. Workspaces that hold recordings keep theirs: it has its original times.
ALTER TABLE workspaces ADD COLUMN keep_telemetry boolean NOT NULL DEFAULT false;
