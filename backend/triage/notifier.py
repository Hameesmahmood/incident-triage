"""Sends the alerts in the outbox to Slack and to webhooks.

The database queues an alert together with the event it is about (0008_alerts.sql). Here each one is claimed
by moving its next try ahead, and sent after that is committed. A worker that dies in between leaves it to be
tried again, so an alert can arrive twice, with the same webhook-id, but isn't lost.
"""

import asyncio
import hmac
import json
import logging
import socket
import time
from base64 import b64encode
from ipaddress import ip_address

import httpx
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("triage.notifier")
# It logs the address of every request, and ours are secrets.
logging.getLogger("httpx").setLevel(logging.WARNING)

SECONDS = 10
# Tests put a receiver here.
_transport: httpx.AsyncBaseTransport | None = None

# Six tries: after half a minute, then 2, 8, 32 and 128 minutes.
_CLAIM = """
WITH due AS (
    UPDATE alert_outbox SET tries_left = tries_left - 1,
        next_try = now() + interval '30 seconds' * 4 ^ (6 - tries_left)
    WHERE id IN (SELECT id FROM alert_outbox WHERE sent_at IS NULL AND tries_left > 0 AND next_try <= now()
                 ORDER BY next_try LIMIT 10 FOR UPDATE SKIP LOCKED)
    RETURNING id, channel_id, event_id)
SELECT due.id, c.kind, c.url, c.signing_key, w.id AS workspace_id, w.name AS workspace, e.kind AS event,
    i.id AS incident_id, i.title, i.severity, i.status, i.opened_at,
    ARRAY(SELECT DISTINCT service FROM signals s WHERE s.incident_id = i.id ORDER BY service) AS services,
    CASE WHEN r.id IS NOT NULL THEN jsonb_build_object('id', r.id, 'status', r.status,
        'category', r.category, 'confidence', r.confidence, 'summary', r.summary,
        'suggested_fix', r.suggested_fix, 'reason', r.reason) END AS investigation
FROM due JOIN alert_channels c ON c.id = due.channel_id JOIN workspaces w ON w.id = c.workspace_id
    LEFT JOIN incident_events e ON e.id = due.event_id LEFT JOIN incidents i ON i.id = e.incident_id
    -- A run and the event that says it ended are stored in one transaction, so at the same time.
    LEFT JOIN investigations r ON e.kind = 'investigated' AND r.incident_id = i.id AND r.finished_at = e.at
"""


class NotSent(Exception):
    """Says why, for people to read. Never says the address."""


async def public_address(url: httpx.URL) -> str:
    """The address to connect to. Someone could name a host that leads inside our own network, or change
    where it leads after we looked, so the connection is made to the very address that was checked. IPv4
    only: the many ways to write a private address in IPv6 then don't matter."""
    try:
        async with asyncio.timeout(SECONDS):
            found = await asyncio.get_running_loop().getaddrinfo(
                url.raw_host.decode("ascii"), url.port or 443, family=socket.AF_INET, type=socket.SOCK_STREAM
            )
    except (OSError, UnicodeError, TimeoutError):
        raise NotSent("The address could not be found") from None
    addresses = [ip_address(to[0]) for *_, to in found]
    if not all(a.is_global and not a.is_multicast for a in addresses):
        raise NotSent("The address is not on the public internet")
    return str(addresses[0])


def signature(key: bytes, id: str, at: int, body: bytes) -> str:
    """As in the Standard Webhooks spec, so receivers can check it with a library they already have."""
    return "v1," + b64encode(hmac.digest(key, f"{id}.{at}.".encode() + body, "sha256")).decode()


async def notify(pool: AsyncConnectionPool, app_url: str) -> None:
    """Send what is due, a few at a time so that one slow receiver doesn't hold up the rest."""
    async with pool.connection() as conn:
        due = await (await conn.execute(_CLAIM)).fetchall()
    if due:
        # The pool knows a connection by its address only. Kept open, one that was checked for one name could
        # be used for another at the same address.
        once = httpx.Limits(max_keepalive_connections=0)
        client = httpx.AsyncClient(timeout=None, trust_env=False, limits=once, transport=_transport)  # noqa: S113
        async with client:
            await asyncio.gather(*(_send(pool, client, app_url, alert) for alert in due))


async def _send(pool: AsyncConnectionPool, client: httpx.AsyncClient, app_url: str, alert: dict) -> None:
    error = None
    try:
        await _post(
            client, alert, _slack(alert, app_url) if alert["kind"] == "slack" else _event(alert, app_url)
        )
    except NotSent as e:
        error = str(e)
    except Exception as e:
        # Only the kind of error: its text could hold the address.
        log.error("Alert %s broke: %s", alert["id"], type(e).__name__)
        error = "Something went wrong in the app"
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE alert_outbox SET error = %(e)s, sent_at = CASE WHEN %(e)s::text IS NULL THEN now() END"
            " WHERE id = %(id)s",
            {"e": error, "id": alert["id"]},
        )


async def _post(client: httpx.AsyncClient, alert: dict, message: dict) -> None:
    url, body = httpx.URL(alert["url"]), json.dumps(message).encode()
    headers = {"host": url.netloc.decode("ascii"), "content-type": "application/json"}
    if key := alert["signing_key"]:
        id, at = str(alert["id"]), int(time.time())
        headers |= {
            "webhook-id": id,
            "webhook-timestamp": str(at),
            "webhook-signature": signature(key, id, at, body),
        }
    address = await public_address(url)
    try:
        # The certificate is still checked against the name. What the server says is never read.
        async with (
            asyncio.timeout(SECONDS),
            client.stream(
                "POST",
                url.copy_with(host=address),
                content=body,
                headers=headers,
                extensions={"sni_hostname": url.raw_host.decode("ascii")},
            ) as answer,
        ):
            status = answer.status_code
    except TimeoutError:
        raise NotSent(f"The server didn't answer in {SECONDS} seconds") from None
    except httpx.HTTPError:
        raise NotSent("The server could not be reached") from None
    if not 200 <= status < 300:
        raise NotSent(f"The server answered {status}")


def _link(alert: dict, app_url: str) -> str:
    return f"{app_url}/w/{alert['workspace_id']}/incidents/{alert['incident_id']}"


def _event(alert: dict, app_url: str) -> dict:
    kind = {"opened": "incident.opened", "investigated": "investigation.finished"}.get(alert["event"], "test")
    message = {"type": kind, "workspace": {"id": str(alert["workspace_id"]), "name": alert["workspace"]}}
    if kind == "test":
        return message
    return message | {
        "incident": {
            "id": str(alert["incident_id"]),
            **{k: alert[k] for k in ("title", "severity", "status")},
            "opened_at": alert["opened_at"].isoformat(),
            "services": alert["services"],
            "url": _link(alert, app_url),
        },
        "investigation": alert["investigation"],
    }


def _slack(alert: dict, app_url: str) -> dict:
    def safe(text: str) -> str:
        # Names and summaries come from telemetry. Unescaped, <!channel> in one would call everyone.
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    if alert["event"] is None:
        return {"text": f"This is a test. Incidents in {safe(alert['workspace'])} will be announced here."}
    run = alert["investigation"]
    if alert["event"] == "opened":
        lines = [
            f"{alert['severity'].capitalize()} incident in {safe(alert['workspace'])},"
            f" affecting {safe(', '.join(alert['services']))}."
        ]
    elif run and run["status"] == "diagnosed":
        lines = [
            f"Cause found, {run['confidence']} confidence: {safe(run['summary'])}",
            f"Suggested fix: {safe(run['suggested_fix'])}",
        ]
    elif run and run["status"] == "inconclusive":
        lines = [f"The investigation found no clear cause. {safe(run['summary'] or run['reason'] or '')}"]
    else:
        lines = [f"The investigation failed. {safe(run['reason'] or '') if run else ''}"]
    title = f"*{safe(alert['title'])}*"
    return {"text": "\n".join([title, *lines, f"<{_link(alert, app_url)}|Open the incident>"])}
