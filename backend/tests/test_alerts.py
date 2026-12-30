"""Alerts, up to the edge of the app: a scripted receiver stands in for Slack and for other servers."""

import hashlib
import hmac
import json
import logging
import socket
from base64 import b64decode, b64encode
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tests.telemetry import Telemetry
from tests.test_agent import DIAGNOSIS, MODEL, SEARCH, Model, says, uses
from tests.test_incidents import join
from triage import notifier
from triage.detector import detect_all
from triage.investigator import investigate_next

PUBLIC = "93.184.216.34"
HOOK = "https://hooks.example.com/in/s3cret?key=s3cret"


class Receiver:
    def __init__(self):
        self.requests, self.status = [], 204

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.requests.append(request)
        return httpx.Response(self.status, headers={"location": "https://elsewhere.example.com/"})


@pytest.fixture
def names(monkeypatch):
    """What each host name resolves to. Everything else is looked up for real."""
    known = {"hooks.example.com": PUBLIC, "hooks.slack.com": PUBLIC}
    real = socket.getaddrinfo

    def look_up(host, *args, **kwargs):
        host = host.decode() if isinstance(host, bytes) else host
        return real(known.get(host, host), *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    return known


@pytest.fixture
def receiver(monkeypatch, names):
    r = Receiver()
    monkeypatch.setattr(notifier, "_transport", httpx.MockTransport(r))
    return r


async def add(c, kind="webhook", url=HOOK, name="Ours"):
    return await c.post(f"{c.ws}/alert-channels", json={"kind": kind, "name": name, "url": url})


async def break_shop(app, shop, service="shop-api"):
    now = datetime.now(UTC)
    t = Telemetry()
    for i in range(20):
        trace, _ = t.span(now - timedelta(seconds=i + 1), service=service, error="500")
        t.log(now - timedelta(seconds=i + 1), "Checkout broke", severity="error", trace=trace)
    await t.send(shop)
    await detect_all(app.state.pool, now)


async def send(app):
    await notifier.notify(app.state.pool, "https://triage.example.com")


async def make_due(app):
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE alert_outbox SET next_try = now()")


async def last(shop) -> dict:
    [channel] = (await shop.get(f"{shop.ws}/alert-channels")).json()
    return channel["last"]


async def test_an_incident_and_its_diagnosis_reach_a_webhook(app, shop, receiver):
    secret = (await add(shop)).json()["secret"]
    await shop.patch(shop.ws, json={"auto_investigate": True})
    await break_shop(app, shop)
    await send(app)
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE investigations SET not_before = now()")
    model = Model(says(uses("search_logs", SEARCH)), says(uses("submit_diagnosis", DIAGNOSIS)))
    assert await investigate_next(app.state.pool, model.client, MODEL)
    await send(app)
    await send(app)  # nothing is left to send

    opened, diagnosed = (json.loads(r.content) for r in receiver.requests)
    [incident] = (await shop.get(f"{shop.ws}/incidents")).json()["incidents"]
    link = f"https://triage.example.com/w/{shop.ws.split('/')[-1]}/incidents/{incident['id']}"
    assert (opened["type"], opened["investigation"]) == ("incident.opened", None)
    assert opened["incident"] == {
        "id": incident["id"],
        "title": "Requests to shop-api are failing",
        "severity": "critical",
        "status": "open",
        "opened_at": incident["opened_at"].replace("Z", "+00:00"),
        "services": ["shop-api"],
        "url": link,
    }
    assert diagnosed["type"] == "investigation.finished"
    assert diagnosed["investigation"]["status"] == "diagnosed"
    assert diagnosed["investigation"]["summary"] == DIAGNOSIS["summary"]

    # Checked the way the Standard Webhooks spec tells a receiver to.
    for r in receiver.requests:
        id, at = r.headers["webhook-id"], r.headers["webhook-timestamp"]
        key = b64decode(secret.removeprefix("whsec_"))
        mac = hmac.new(key, f"{id}.{at}.".encode() + r.content, hashlib.sha256).digest()
        assert r.headers["webhook-signature"] == "v1," + b64encode(mac).decode()
        assert abs(datetime.now(UTC).timestamp() - int(at)) < 60
        # It connects to the address that was checked, as the host that was named.
        assert (r.url.host, r.headers["host"]) == (PUBLIC, "hooks.example.com")
        assert r.extensions["sni_hostname"] == "hooks.example.com"
    assert (await last(shop))["sent"]


def test_the_signature_matches_the_specs_example():
    key = b64decode("MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
    signed = notifier.signature(key, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, b'{"test": 2432232314}')
    assert signed == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


async def test_slack_gets_text_that_can_not_call_everyone(app, shop, receiver):
    r = await add(shop, "slack", "https://hooks.slack.com/services/T0/B0/s3cret")
    assert r.status_code == 201 and "secret" not in r.json()
    await break_shop(app, shop, service="<!channel> & co")
    await send(app)
    [request] = receiver.requests
    text = json.loads(request.content)["text"]
    assert "Requests to &lt;!channel&gt; &amp; co are failing" in text and "<!channel>" not in text
    assert "<https://triage.example.com/w/" in text


async def test_a_failed_alert_is_tried_again_and_then_given_up(app, shop, receiver):
    await add(shop)
    await break_shop(app, shop)
    receiver.status = 500
    await send(app)
    await send(app)  # it isn't due yet
    assert len(receiver.requests) == 1
    tried = await last(shop)
    assert (tried["sent"], tried["error"]) == (False, "The server answered 500")
    assert datetime.fromisoformat(tried["next_try"]) > datetime.now(UTC)
    for _ in range(8):
        await make_due(app)
        await send(app)
    assert len(receiver.requests) == 6
    # The same id each time, so a receiver can tell a repeat from a new alert.
    assert len({r.headers["webhook-id"] for r in receiver.requests}) == 1
    assert (await last(shop))["next_try"] is None


async def test_redirects_are_not_followed(app, shop, receiver):
    await add(shop)
    await break_shop(app, shop)
    receiver.status = 302
    await send(app)
    assert len(receiver.requests) == 1 and (await last(shop))["error"] == "The server answered 302"


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://2130706433/",  # the same, as one number
        "https://10.1.2.3/",
        "https://169.254.169.254/latest/meta-data",
        "https://100.64.0.1/",
        "https://224.0.0.1/",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://user:pass@hooks.example.com/",
        "https:///path",
        "not a url",
    ],
)
async def test_addresses_that_are_not_public_are_refused(shop, receiver, url):
    r = await add(shop, url=url)
    assert (r.status_code, r.json()["error"]["type"]) == (400, "invalid_request")


async def test_a_name_that_starts_to_point_inside_is_refused_when_sending(app, shop, receiver, names):
    await add(shop)
    await break_shop(app, shop)
    names["hooks.example.com"] = "127.0.0.1"
    await send(app)
    assert receiver.requests == []
    assert (await last(shop))["error"] == "The address is not on the public internet"


async def test_a_slack_channel_only_goes_to_slack(shop, receiver):
    for url in (
        HOOK,
        "https://hooks.slack.com.example.com/services/x",
        "https://hooks.slack.com:8443/services/x",
    ):
        assert (await add(shop, "slack", url)).status_code == 400


async def test_the_address_is_never_shown_or_logged(app, shop, receiver, caplog):
    caplog.set_level(logging.DEBUG)
    await add(shop)
    await break_shop(app, shop)
    await send(app)

    async def refuse(_):
        raise httpx.ConnectError(f"could not reach {HOOK}")

    notifier._transport = httpx.MockTransport(refuse)
    await shop.post(
        f"{shop.ws}/alert-channels/{(await shop.get(f'{shop.ws}/alert-channels')).json()[0]['id']}/test"
    )
    await send(app)
    shown = (await shop.get(f"{shop.ws}/alert-channels")).text
    assert "hooks.example.com" in shown and "reached" in shown
    async with app.state.pool.connection() as conn:
        audit = await (await conn.execute("SELECT action, detail FROM audit_log")).fetchall()
    assert "alert_channel.created" in str(audit)
    for text in (shown, str(audit), caplog.text):
        assert "s3cret" not in text


async def test_a_test_is_tried_once(app, shop, receiver):
    channel = (await add(shop)).json()
    path = f"{shop.ws}/alert-channels/{channel['id']}"
    receiver.status = 404
    assert (await shop.post(f"{path}/test")).status_code == 202
    await send(app)
    await make_due(app)
    await send(app)
    [request] = receiver.requests
    assert json.loads(request.content)["type"] == "test"
    result = await last(shop)
    assert (result["test"], result["error"], result["next_try"]) == (True, "The server answered 404", None)
    assert (await shop.delete(path)).status_code == 204
    assert (await shop.post(f"{path}/test")).status_code == 404


async def test_who_may_add_a_channel(app, shop, receiver, signed_up):
    responder = await join(shop, signed_up, "responder")
    responder.ws = shop.ws
    assert (await add(responder)).status_code == 403
    assert (await responder.get(f"{shop.ws}/alert-channels")).status_code == 403
    original = app.state.settings
    try:
        # Anyone can sign up on a public host, and must not get to aim it at other people's servers.
        app.state.settings = replace(original, live_run_emails=frozenset(["someone@example.com"]))
        assert (await add(shop)).status_code == 403
    finally:
        app.state.settings = original
    codes = [(await add(shop)).status_code for _ in range(11)]
    assert codes == [201] * 10 + [409]
    # A channel outlives the membership of whoever added it, so the list says who that was.
    channels = (await shop.get(f"{shop.ws}/alert-channels")).json()
    assert {c["added_by"] for c in channels} == {shop.user["name"]}
