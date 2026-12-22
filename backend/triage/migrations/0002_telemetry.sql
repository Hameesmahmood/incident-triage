CREATE TABLE ingest_tokens (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    name         text NOT NULL,
    token_hash   bytea NOT NULL UNIQUE,
    created_by   uuid REFERENCES users ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    revoked_at   timestamptz
);
CREATE INDEX ingest_tokens_workspace ON ingest_tokens (workspace_id);

CREATE TABLE services (
    workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    name         text NOT NULL,
    last_seen    timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, name)
);

CREATE TABLE spans (
    workspace_id   uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    trace_id       text NOT NULL,
    span_id        text NOT NULL,
    parent_id      text,
    service        text NOT NULL,
    name           text NOT NULL,
    kind           text NOT NULL,
    started_at     timestamptz NOT NULL,
    duration_ms    double precision NOT NULL,
    status         text NOT NULL CHECK (status IN ('unset', 'ok', 'error')),
    status_message text NOT NULL,
    attributes     jsonb NOT NULL,
    events         jsonb NOT NULL,
    -- Leads with the workspace: the same recording can be loaded into several.
    PRIMARY KEY (workspace_id, trace_id, span_id)
);
CREATE INDEX spans_time ON spans (workspace_id, started_at);

CREATE TABLE logs (
    workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    -- A hash of the content, so a retried export is stored once and the id survives reloading a recording.
    id           text NOT NULL,
    at           timestamptz NOT NULL,
    service      text NOT NULL,
    severity     text NOT NULL,
    body         text NOT NULL,
    trace_id     text,
    span_id      text,
    attributes   jsonb NOT NULL,
    search       tsvector NOT NULL GENERATED ALWAYS AS (
        to_tsvector('simple', body || ' ' || coalesce(attributes ->> 'exception.type', '')
                                   || ' ' || coalesce(attributes ->> 'exception.message', ''))
    ) STORED,
    PRIMARY KEY (workspace_id, id)
);
CREATE INDEX logs_time ON logs (workspace_id, at DESC, id DESC);
CREATE INDEX logs_trace ON logs (workspace_id, trace_id) WHERE trace_id IS NOT NULL;
CREATE INDEX logs_search ON logs USING gin (search);

CREATE TABLE changes (
    workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    id           text NOT NULL, -- the id of the log that announced it
    at           timestamptz NOT NULL,
    service      text NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('deploy', 'config_change')),
    summary      text NOT NULL,
    attributes   jsonb NOT NULL,
    PRIMARY KEY (workspace_id, id)
);
CREATE INDEX changes_time ON changes (workspace_id, at DESC);
