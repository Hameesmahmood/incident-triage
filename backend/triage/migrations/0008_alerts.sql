CREATE TABLE alert_channels (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('slack', 'webhook')),
    name         text NOT NULL,
    -- Both are secrets. Whoever has a Slack address can post to its channel. Neither can be a hash: they are used.
    url          text NOT NULL,
    signing_key  bytea, -- only for webhooks
    created_by   uuid REFERENCES users ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX alert_channels_workspace ON alert_channels (workspace_id);

CREATE TABLE alert_outbox (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    channel_id uuid NOT NULL REFERENCES alert_channels ON DELETE CASCADE,
    event_id   bigint REFERENCES incident_events ON DELETE CASCADE, -- null: a test someone asked for
    created_at timestamptz NOT NULL DEFAULT now(),
    tries_left integer NOT NULL DEFAULT 6,
    next_try   timestamptz NOT NULL DEFAULT now(),
    sent_at    timestamptz,
    error      text
);
CREATE INDEX alert_outbox_due ON alert_outbox (next_try) WHERE sent_at IS NULL AND tries_left > 0;
CREATE INDEX alert_outbox_channel ON alert_outbox (channel_id, created_at DESC);

-- A trigger, so that an event and its alerts are stored together or not at all, whichever code adds the event.
CREATE FUNCTION queue_alerts() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO alert_outbox (channel_id, event_id)
    SELECT c.id, NEW.id FROM alert_channels c JOIN incidents i ON i.workspace_id = c.workspace_id
    WHERE i.id = NEW.incident_id;
    RETURN NULL;
END $$;
CREATE TRIGGER queue_alerts AFTER INSERT ON incident_events
    FOR EACH ROW WHEN (NEW.kind IN ('opened', 'investigated')) EXECUTE FUNCTION queue_alerts();
