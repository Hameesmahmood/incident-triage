ALTER TABLE users
    -- Runs the whole site. Given and taken only by `python -m triage.site_admin`, never by the app itself.
    ADD COLUMN is_site_admin boolean NOT NULL DEFAULT false,
    -- May do what costs money or space: investigations, connected systems, alerts, the Lab.
    ADD COLUMN live_runs     boolean NOT NULL DEFAULT false,
    ADD COLUMN disabled_at   timestamptz,
    ADD COLUMN last_seen_at  timestamptz,
    ADD CONSTRAINT visitor_only_looks CHECK (NOT is_visitor OR NOT (is_site_admin OR live_runs));
CREATE INDEX users_time ON users (created_at DESC, id DESC);

-- Set by a site admin, and out of reach of the workspace's own admins.
ALTER TABLE workspaces ADD COLUMN ai_paused boolean NOT NULL DEFAULT false;
CREATE INDEX workspaces_time ON workspaces (created_at DESC, id DESC);

-- One link for each account: a new one replaces the last.
CREATE TABLE password_resets (
    user_id    uuid PRIMARY KEY REFERENCES users ON DELETE CASCADE,
    token_hash bytea NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL
);

-- Names as text and no references, because this has to outlive the accounts and workspaces it is about.
CREATE TABLE site_admin_log (
    id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at     timestamptz NOT NULL DEFAULT now(),
    actor  text NOT NULL,
    action text NOT NULL,
    target text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}'
);

-- One row, written over while a worker runs.
CREATE TABLE worker_beat (
    one           boolean PRIMARY KEY DEFAULT true CHECK (one),
    at            timestamptz NOT NULL,
    investigates  boolean NOT NULL,
    daily_cap_usd numeric(10, 2)
);
