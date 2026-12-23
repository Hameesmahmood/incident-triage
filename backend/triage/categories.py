"""The kinds of root cause a diagnosis can name. The agent and the rule-based baseline choose from these."""

CATEGORIES = {
    "db_unavailable": "The database can't be reached at all: it is down, or the address or port is wrong.",
    "db_pool_exhausted": "The database works, but every pooled connection is held, usually by slow queries,"
    " so other requests time out waiting for one.",
    "dependency_slow": "A service this one calls answers, but far too slowly.",
    "dependency_errors": "A service this one calls is failing by its own fault (5xx answers or"
    " refused calls).",
    "bad_deploy": "A new release contains a bug.",
    "config_change": "A changed setting has a wrong value. The code is the same as before.",
    "poison_message": "One queued job can never succeed and is retried over and over, holding up the rest.",
    "deadlock": "Transactions lock the same database rows in different orders and block each other.",
    "credential_expired": "A service rejects our key, token or password (401 or 403): expired, revoked"
    " or rotated.",
    "worker_crash": "A background process keeps dying and restarting, for example out of memory.",
}
