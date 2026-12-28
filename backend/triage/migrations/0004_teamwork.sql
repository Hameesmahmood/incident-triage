CREATE TABLE comments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    author_id   uuid REFERENCES users ON DELETE SET NULL,
    body        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX comments_incident ON comments (incident_id, created_at);

-- One verdict per investigation: the team's, whoever gave it last.
CREATE TABLE feedback (
    investigation_id uuid PRIMARY KEY REFERENCES investigations ON DELETE CASCADE,
    user_id          uuid REFERENCES users ON DELETE SET NULL,
    correct          boolean NOT NULL,
    category         text, -- what it really was, when the diagnosis was wrong and someone knows
    note             text NOT NULL,
    at               timestamptz NOT NULL DEFAULT now(),
    CHECK (NOT correct OR category IS NULL)
);
