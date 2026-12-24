"""Start each failure in the running stack and check that its symptoms reach the triage app, that they
stop afterwards, that nothing in the telemetry gives the answer away, and that an incident is opened.

    docker compose up -d --build --wait && python shop/check_faults.py [category ...]
"""

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
CONTROL = "http://127.0.0.1:8100"
APPEARS_WITHIN = 90
CLEARS_WITHIN = 60
DETECTED_WITHIN = 60
QUIET_SECONDS = 4

ERROR_SPAN = "SELECT count(*) FROM spans WHERE started_at > %(t)s AND "
INCIDENTS = "SELECT count(*) FROM incidents WHERE opened_at > %(t)s"
LAST_BACKLOG = (
    "SELECT severity FROM logs WHERE body LIKE '%%confirmations waiting%%' ORDER BY at DESC LIMIT 1"
)
LOG = "SELECT count(*) FROM logs WHERE at > %(t)s AND "
EXCEPTION = (
    "EXISTS (SELECT 1 FROM jsonb_array_elements(events) e"
    " WHERE e -> 'attributes' ->> 'exception.message' LIKE '{}')"
)
PAYMENT_STATUS = "service = 'payments' AND attributes ->> 'http.response.status_code' = '{}'"

# What each failure must look like: a count, and the fewest that would mean it is really happening.
SYMPTOMS = {
    "db_unavailable": [
        (ERROR_SPAN + "service = 'shop-api' AND " + EXCEPTION.format("%%couldn''t get a connection%%"), 5),
        (LOG + "service = 'shop-api' AND body LIKE '%%onnection refused%%'", 1),
    ],
    "db_pool_exhausted": [
        (ERROR_SPAN + "service = 'shop-api' AND " + EXCEPTION.format("%%couldn''t get a connection%%"), 5),
        (ERROR_SPAN + "attributes ->> 'db.query.text' LIKE '%%sales_report%%' AND duration_ms > 10000", 1),
    ],
    "dependency_slow": [
        (ERROR_SPAN + "service = 'payments' AND duration_ms > 3000", 5),
        (LOG + "service = 'shop-api' AND body = 'Payment failed'", 3),
    ],
    "dependency_errors": [
        (ERROR_SPAN + PAYMENT_STATUS.format(503), 10),
        (LOG + "service = 'shop-api' AND body = 'Payment failed'", 3),
    ],
    "bad_deploy": [
        ("SELECT count(*) FROM changes WHERE at > %(t)s AND kind = 'deploy' AND service = 'shop-api'", 1),
        (LOG + "service = 'shop-api' AND attributes ->> 'exception.type' = 'KeyError'", 3),
        (ERROR_SPAN + "status = 'error' AND attributes ->> 'service.version' = '1.5.0'", 3),
    ],
    "config_change": [
        ("SELECT count(*) FROM changes WHERE at > %(t)s AND kind = 'config_change'", 1),
        (LOG + "attributes ->> 'exception.message' LIKE 'Unknown tax region%%'", 5),
    ],
    "poison_message": [
        (LOG + "service = 'shop-worker' AND body LIKE 'Job %% failed on attempt %%'", 5),
        (LOG + "service = 'shop-api' AND severity = 'warn' AND body LIKE '%%confirmations waiting%%'", 1),
    ],
    "deadlock": [
        (ERROR_SPAN + EXCEPTION.format("deadlock detected%%"), 2),
    ],
    "credential_expired": [
        (ERROR_SPAN + PAYMENT_STATUS.format(401), 10),
        (LOG + "service = 'shop-api' AND body = 'Payment failed'", 3),
    ],
    "worker_crash": [
        (LOG + "body = 'Worker started'", 2),
        (LOG + "service = 'shop-api' AND severity = 'warn' AND body LIKE '%%confirmations waiting%%'", 1),
    ],
}

# Words that would name the answer. Postgres's own "deadlock detected" is a real symptom, so that one is
# allowed. \m and \M are word boundaries: "default" contains "fault".
LEAKS = r"""
SELECT count(*), min(substring(t FROM '.{0,60}\m(?:lab|fault|faults|inject|injected|decoy|poison|mock|
|db_unavailable|db_pool_exhausted|dependency_slow|dependency_errors|bad_deploy|poison_message|
|credential_expired|worker_crash)\M.{0,60}'))
FROM (SELECT spans::text t FROM spans WHERE started_at > %(t)s
      UNION ALL SELECT logs::text FROM logs WHERE at > %(t)s) x
WHERE t ~* '\m(lab|fault|faults|inject|injected|decoy|poison|mock|db_unavailable|db_pool_exhausted|
|dependency_slow|dependency_errors|bad_deploy|poison_message|credential_expired|worker_crash)\M'
""".replace("|\n|", "|").strip()


# Traces recorded as touched by the failure that show nothing wrong. They would count as good evidence, so
# there must be none. A crash can also show as a confirmation that never arrived.
UNEXPLAINED = """
SELECT count(*) FROM (
    SELECT 1 FROM spans WHERE trace_id = ANY('{%(hits)s}') GROUP BY trace_id
    HAVING NOT bool_or(status = 'error' OR duration_ms > 3000
                       OR (attributes ->> 'process.memory_mb')::int > 130
                       OR (attributes ->> 'job.attempt')::int > 1)
       AND NOT (%(crash)s AND NOT bool_or(name = 'send confirmation'))
) x
"""


def sql(text: str, since: str) -> list[str]:
    text = text.replace("%(t)s", f"'{since}'").replace("%%", "%")
    command = ["docker", "compose", "exec", "-T", "app-db", "psql", "-U", "triage", "-AtX", "-c", text]
    out = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    return out.stdout.strip().split("|", 1)


def now() -> str:
    return sql("SELECT now()", "")[0]


def control(method: str, path: str, body: dict | None = None):
    request = urllib.request.Request(  # noqa: S310
        CONTROL + path,
        method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"authorization": "Bearer local-control-token", "content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as r:  # noqa: S310
        raw = r.read()
    return json.loads(raw) if raw else None


def counts(category: str, since: str) -> list[int]:
    return [int(sql(query, since)[0]) for query, _ in SYMPTOMS[category]]


def present(category: str, since: str) -> bool:
    return all(n >= least for n, (_, least) in zip(counts(category, since), SYMPTOMS[category], strict=True))


def wait_until(condition, seconds: float) -> float | None:
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        if condition():
            return time.monotonic() - started
        time.sleep(1)
    return None


def errors(since: str) -> int:
    return int(sql(ERROR_SPAN + "service = 'storefront' AND status = 'error'", since)[0]) + int(
        sql(LOG + "severity = 'error'", since)[0]
    )


def quiet() -> bool:
    since = now()
    time.sleep(QUIET_SECONDS)
    placed = int(sql(LOG + "body LIKE 'Order %% placed'", since)[0])
    # The queue must have drained too, or this failure's backlog would show up in the next one.
    backlog = sql(LAST_BACKLOG, "")
    # The odd payment fails twice in a row even on a good day.
    return errors(since) <= 1 and placed > 0 and backlog == ["info"]


def main() -> int:
    chosen = sys.argv[1:] or list(SYMPTOMS)
    control("DELETE", "/faults/active")
    if wait_until(quiet, CLEARS_WITHIN) is None:
        print("The shop is not healthy to begin with")
        return 1
    failed = 0
    for category in chosen:
        # The detector ignores what came before an incident was resolved, so each failure opens its own.
        sql("UPDATE incidents SET status = 'resolved', resolved_at = now() WHERE status <> 'resolved'", "")
        before = now()
        time.sleep(2)
        premature = present(category, before)
        since = now()
        fault = control(
            "POST",
            "/faults",
            {"category": category, "extras": ["release"] if category.startswith("dependency") else []},
        )
        appeared = wait_until(lambda c=category, s=since: present(c, s), APPEARS_WITHIN)
        opened = wait_until(lambda s=since: sql(INCIDENTS, s)[0] != "0", DETECTED_WITHIN)
        time.sleep(1)  # let the last hits reach the table
        hits = control("GET", f"/faults/{fault['id']}/hits")
        seen = counts(category, since)
        control("DELETE", "/faults/active")
        cleared = wait_until(quiet, CLEARS_WITHIN)
        query = UNEXPLAINED.replace("%(hits)s", ",".join(hits))
        unexplained = int(sql(query.replace("%(crash)s", str(category == "worker_crash")), since)[0])
        leaks, example = [*sql(LEAKS, since), ""][:2]
        ok = appeared is not None and cleared is not None and leaks == "0" and not premature
        ok = ok and len(hits) > 0 and unexplained == 0 and opened is not None
        failed += not ok
        took = f"{appeared:.0f}s" if appeared is not None else "never"
        clear = f"{cleared:.0f}s" if cleared is not None else "never"
        titles = sql("SELECT string_agg(title, '; ') FROM incidents WHERE opened_at > %(t)s", since)[0]
        print(
            f"{'ok  ' if ok else 'FAIL'} {category:19} appeared {took:>5}  cleared {clear:>5}"
            f"  symptoms {seen}  traces hit {len(hits)} ({unexplained} healthy)  leaks {leaks} {example}"
            f"  incident: {titles or 'none'}",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
