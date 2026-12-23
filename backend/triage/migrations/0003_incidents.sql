-- Off until someone turns it on: every investigation costs money.
ALTER TABLE workspaces ADD COLUMN auto_investigate boolean NOT NULL DEFAULT false;

CREATE TABLE incidents (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    title           text NOT NULL,
    severity        text NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved')),
    assignee_id     uuid REFERENCES users ON DELETE SET NULL,
    opened_at       timestamptz NOT NULL,
    last_signal_at  timestamptz NOT NULL,
    acknowledged_at timestamptz,
    resolved_at     timestamptz
);
CREATE INDEX incidents_time ON incidents (workspace_id, opened_at DESC, id DESC);

-- Rows under an incident carry no workspace of their own; they are only reached through it.
CREATE TABLE signals (
    incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    rule        text NOT NULL,
    service     text NOT NULL,
    detail      text NOT NULL,
    first_seen  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL,
    PRIMARY KEY (incident_id, rule, service)
);

CREATE TABLE incident_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    at          timestamptz NOT NULL DEFAULT now(),
    actor_id    uuid REFERENCES users ON DELETE SET NULL, -- null: the app itself
    kind        text NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX incident_events_incident ON incident_events (incident_id, id);

CREATE TABLE investigations (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    incident_id        uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    requested_by       uuid REFERENCES users ON DELETE SET NULL, -- null: started automatically
    status             text NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued', 'running', 'diagnosed', 'inconclusive', 'failed')),
    model              text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    not_before         timestamptz NOT NULL DEFAULT now(),
    started_at         timestamptz,
    finished_at        timestamptz,
    -- The only telemetry the run may read. Fixed when it starts, so it can be repeated on a recording.
    window_start       timestamptz NOT NULL,
    as_of              timestamptz,
    input_tokens       integer NOT NULL DEFAULT 0,
    cache_write_tokens integer NOT NULL DEFAULT 0,
    cache_read_tokens  integer NOT NULL DEFAULT 0,
    output_tokens      integer NOT NULL DEFAULT 0,
    cost_usd           numeric(10, 6) NOT NULL DEFAULT 0,
    -- Why it ended without a diagnosis, for people to read.
    reason             text,
    category           text,
    summary            text,
    confidence         text CHECK (confidence IN ('low', 'medium', 'high')),
    suggested_fix      text,
    evidence           jsonb NOT NULL DEFAULT '[]'
);
CREATE INDEX investigations_incident ON investigations (incident_id, created_at DESC);
CREATE INDEX investigations_spend ON investigations (workspace_id, started_at);
CREATE UNIQUE INDEX investigations_one_active ON investigations (incident_id)
    WHERE status IN ('queued', 'running');

CREATE TABLE investigation_steps (
    investigation_id uuid NOT NULL REFERENCES investigations ON DELETE CASCADE,
    n                integer NOT NULL,
    at               timestamptz NOT NULL DEFAULT now(),
    kind             text NOT NULL CHECK (kind IN ('note', 'tool')),
    tool             text,
    input            jsonb,
    output           text NOT NULL,
    -- What the short names in the output (L3, S7) stand for.
    refs             jsonb NOT NULL DEFAULT '{}',
    is_error         boolean NOT NULL DEFAULT false,
    duration_ms      integer NOT NULL DEFAULT 0,
    PRIMARY KEY (investigation_id, n)
);
