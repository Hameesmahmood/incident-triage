-- Sign-ins and sign-ups are counted here, because a host may run the api as several processes at once.
-- Not worth writing to the log: after a crash the counts just start again.
CREATE UNLOGGED TABLE rate_limits (
    key     text PRIMARY KEY,
    ends_at bigint NOT NULL, -- seconds since 1970, when the count starts again
    used    integer NOT NULL
);
CREATE INDEX rate_limits_ends_at ON rate_limits (ends_at);
