CREATE TABLE IF NOT EXISTS inventory (
    sku   text PRIMARY KEY,
    name  text NOT NULL,
    price numeric(10, 2) NOT NULL,
    stock integer NOT NULL
);
INSERT INTO inventory VALUES
    ('BEAN-01', 'House espresso beans', 14.50, 100000),
    ('BEAN-02', 'Single origin beans', 18.00, 100000),
    ('CUP-01', 'Stoneware cup', 12.00, 100000),
    ('GRIND-01', 'Hand grinder', 64.00, 100000),
    ('KETTLE-01', 'Gooseneck kettle', 79.00, 100000)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS orders (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email      text NOT NULL,
    total      numeric(10, 2) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind        text NOT NULL,
    payload     jsonb NOT NULL,
    traceparent text,
    attempts    integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz
);
CREATE INDEX IF NOT EXISTS jobs_open ON jobs (id) WHERE done_at IS NULL;

CREATE TABLE IF NOT EXISTS settings (key text PRIMARY KEY, value text NOT NULL);
INSERT INTO settings VALUES ('tax_region', 'DE') ON CONFLICT DO NOTHING;

-- The sales report scans one day of history at a time, so a long range is slow.
CREATE OR REPLACE FUNCTION sales_report(days integer) RETURNS TABLE (orders bigint, revenue numeric)
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_sleep(days * 0.004);
    RETURN QUERY SELECT count(*), coalesce(sum(total), 0) FROM orders o
        WHERE o.created_at > now() - make_interval(days => days);
END $$;

-- The lab's own tables. Nothing here is traced, logged or visible to the triage app.
CREATE SCHEMA IF NOT EXISTS lab;
CREATE TABLE IF NOT EXISTS lab.faults (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category   text NOT NULL,
    seed       integer NOT NULL,
    extras     text[] NOT NULL DEFAULT '{}',
    started_at timestamptz NOT NULL DEFAULT now(),
    ended_at   timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_fault ON lab.faults ((true)) WHERE ended_at IS NULL;
CREATE TABLE IF NOT EXISTS lab.fault_hits (
    fault_id bigint NOT NULL REFERENCES lab.faults ON DELETE CASCADE,
    trace_id text NOT NULL,
    PRIMARY KEY (fault_id, trace_id)
);
