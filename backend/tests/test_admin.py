"""The site admin's area: who gets in, what they can do to accounts and workspaces, and what stays written."""

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tests.test_agent import MODEL, Model
from tests.test_demo import demo, visitor  # noqa: F401
from tests.test_incidents import incident, join  # noqa: F401
from triage import site_admin, worker
from triage.auth import verify_password
from triage.investigator import investigate_next

PASSWORD = "correct horse 1"
NOBODY = "0e9a1c5e-0000-4000-8000-00000000dead"


@pytest.fixture(autouse=True)
def settings(app):
    original = app.state.settings
    yield
    app.state.settings = original


async def _run(app, sql: str, *args) -> list[dict]:
    async with app.state.pool.connection() as conn:
        cur = await conn.execute(sql, args or None)
        return await cur.fetchall() if cur.description else []


async def _grant(app, c, answer: str = "yes") -> None:
    async with app.state.pool.connection() as conn:
        await site_admin.run(conn, "grant", c.user["email"], ask=lambda _: answer)


@pytest.fixture
async def admin(app, client, signed_up):
    c = await signed_up("Grace")
    await _grant(app, c)
    # Becoming a site admin ends the sessions from before.
    r = await c.post("/api/auth/login", json={"email": c.user["email"], "password": PASSWORD})
    assert r.status_code == 200
    return c


async def _history(admin) -> list[tuple]:
    entries = (await admin.get("/api/admin/history")).json()["entries"]
    return [(e["actor"], e["action"], e["target"]) for e in entries]


def _sign_in(client, email: str, password: str = PASSWORD):
    c = client()
    return c, c.post("/api/auth/login", json={"email": email, "password": password})


async def test_nobody_else_finds_it(app, client, shop, visitor):  # noqa: F811
    found = 0
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/admin"):
            continue
        for method in methods:
            url = re.sub(r"\{\w+\}", NOBODY, path)
            found += 1
            assert (await shop.request(method, url)).status_code == 404, (method, path)
            assert (await client().request(method, url)).status_code == 401
            assert (await visitor.request(method, url)).status_code == (404 if method == "get" else 403)
    assert found >= 11
    assert (await shop.get("/api/me")).json()["user"]["is_site_admin"] is False


async def test_only_the_command_line_makes_a_site_admin(capsys, app, admin, visitor, signed_up):  # noqa: F811
    assert "is now a site admin" in capsys.readouterr().out
    assert (await admin.get("/api/me")).json()["user"]["is_site_admin"] is True
    ada = await signed_up()
    path = f"/api/admin/users/{ada.user['id']}"
    r = await admin.patch(path, json={"is_site_admin": True})
    assert r.status_code == 400
    async with app.state.pool.connection() as conn:
        for email in ("nobody@example.com", "visitor@demo.invalid"):
            with pytest.raises(SystemExit):
                await site_admin.run(conn, "grant", email)
        await site_admin.run(conn, "revoke", admin.user["email"].upper())
    assert (await admin.get("/api/admin/users")).status_code == 404
    log = await _run(app, "SELECT actor, action, target FROM site_admin_log ORDER BY id")
    assert [tuple(e.values()) for e in log] == [
        ("Command line", "admin.granted", admin.user["email"]),
        ("Command line", "admin.revoked", admin.user["email"]),
    ]


async def test_an_admin_sees_totals_and_not_what_is_inside(admin, shop, incident):  # noqa: F811
    for path in ("", "/incidents", f"/incidents/{incident['id']}", "/logs", "/members"):
        assert (await admin.get(shop.ws + path)).status_code == 404
    [ws] = (await admin.get("/api/admin/workspaces")).json()["workspaces"]
    assert ws["owners"] == [{"id": shop.user["id"], "name": "Ada", "email": shop.user["email"]}]
    assert (ws["name"], ws["members"], ws["records"], ws["incidents"]) == ("Shop", 1, 20, 1)


async def test_finding_an_account(app, admin, signed_up):
    people = [await signed_up(n) for n in ("Ann_x", "Annex", "Bob")]

    async def found(**params) -> list[str]:
        r = await admin.get("/api/admin/users", params=params)
        return [u["name"] for u in r.json()["users"]]

    assert await found() == ["Bob", "Annex", "Ann_x", "Grace"]
    assert await found(q="ann") == ["Annex", "Ann_x"]
    assert await found(q="ANN_") == ["Ann_x"]  # not a wildcard
    assert await found(q=people[2].user["email"]) == ["Bob"]
    first = (await admin.get("/api/admin/users", params={"limit": 3})).json()
    assert await found(cursor=first["next_cursor"]) == ["Grace"]

    await _run(app, "UPDATE users SET last_seen_at = now() - interval '1 day' WHERE name = 'Bob'")
    await people[2].get("/api/me")
    bob = (await admin.get(f"/api/admin/users/{people[2].user['id']}")).json()
    assert datetime.now(UTC) - datetime.fromisoformat(bob["last_seen_at"]) < timedelta(minutes=1)
    assert (bob["sessions"], bob["workspaces"], bob["reset_expires_at"]) == (1, [], None)
    assert not any("password" in k or "hash" in k for k in bob)
    assert (await admin.get(f"/api/admin/users/{NOBODY}")).status_code == 404


async def test_turning_an_account_off_and_on(client, admin, signed_up):
    ada = await signed_up()
    path, email = f"/api/admin/users/{ada.user['id']}", ada.user["email"]
    link = (await admin.post(f"{path}/reset-link", json={"password": PASSWORD})).json()["token"]
    assert (await admin.patch(path, json={"disabled": True})).json()["disabled_at"]
    assert (await ada.get("/api/me")).status_code == 401
    r = await _sign_in(client, email)[1]
    assert (r.status_code, r.json()["error"]["type"]) == (403, "account_disabled")
    # Someone who only guesses learns nothing about the account.
    assert (await _sign_in(client, email, "wrong again")[1]).status_code == 401
    # A link from before is no way back in, and there are no new ones.
    r = await client().post("/api/auth/reset", json={"token": link, "password": "another horse 2"})
    assert r.status_code == 404
    r = await admin.post(f"{path}/reset-link", json={"password": PASSWORD})
    assert r.status_code == 409

    await admin.patch(path, json={"disabled": True})  # no change, so nothing to write down
    back = {"disabled": False, "password": PASSWORD}
    assert (await admin.patch(path, json=back)).json()["disabled_at"] is None
    assert (await ada.get("/api/me")).status_code == 401  # the old session stays ended
    assert (await _sign_in(client, email)[1]).status_code == 200
    me = admin.user["email"]
    assert (await _history(admin))[:3] == [
        (me, "user.enabled", email),
        (me, "user.disabled", email),
        (me, "user.reset_link", email),
    ]


async def test_a_session_of_a_disabled_account_is_no_good_however_it_came(app, admin, signed_up):
    ada = await signed_up()
    # As when signing in and turning off happen at the same moment.
    await _run(app, "UPDATE users SET disabled_at = now() WHERE id = %s", ada.user["id"])
    assert (await ada.get("/api/me")).status_code == 401


async def test_signing_someone_out_everywhere(client, admin, signed_up):
    ada = await signed_up()
    other, r = _sign_in(client, ada.user["email"])
    assert (await r).status_code == 200
    r = await admin.post(f"/api/admin/users/{ada.user['id']}/sign-out")
    assert r.status_code == 204
    assert [(await c.get("/api/me")).status_code for c in (ada, other, admin)] == [401, 401, 200]


async def test_accounts_the_app_may_not_touch(app, admin, signed_up, visitor):  # noqa: F811
    second = await signed_up("Second")
    await _grant(app, second)
    shared = (await visitor.get("/api/me")).json()["user"]["id"]
    again = {"password": PASSWORD}
    for user_id in (admin.user["id"], second.user["id"], shared):
        path = f"/api/admin/users/{user_id}"
        assert (await admin.patch(path, json={"disabled": True})).status_code == 409
        assert (await admin.post(f"{path}/delete", json=again)).status_code == 409
        r = await admin.post(f"{path}/reset-link", json=again)
        # Your own password is yours to change.
        assert r.status_code == (201 if user_id == admin.user["id"] else 409)
    assert (
        await admin.patch(f"/api/admin/users/{shared}", json={"live_runs": True, **again})
    ).status_code == 409


async def test_live_runs_are_given_per_account(app, admin, shop):
    app.state.settings = replace(app.state.settings, live_runs_open=False)
    path = f"/api/admin/users/{shop.user['id']}"
    changed = {"auto_investigate": True}
    assert (await shop.patch(shop.ws, json=changed)).status_code == 403
    allow = {"live_runs": True, "password": PASSWORD}
    assert (await admin.patch(path, json=allow)).json()["live_runs"] is True
    assert (await shop.patch(shop.ws, json=changed)).status_code == 200
    await admin.patch(path, json={"live_runs": False})
    assert (await shop.post(f"{shop.ws}/ingest-tokens", json={"name": "x"})).status_code == 403
    assert [a for _, a, _ in (await _history(admin))[:2]] == ["user.live_runs_off", "user.live_runs_on"]


async def test_a_reset_link_works_once(app, client, admin, signed_up):
    ada = await signed_up()
    path = f"/api/admin/users/{ada.user['id']}/reset-link"
    old, link = [(await admin.post(path, json={"password": PASSWORD})).json() for _ in range(2)]
    until = datetime.fromisoformat(link["expires_at"]) - datetime.now(UTC)
    assert timedelta(hours=23) < until < timedelta(hours=25)
    stored = await _run(app, "SELECT token_hash FROM password_resets")
    assert len(stored) == 1 and link["token"].encode() not in bytes(stored[0]["token_hash"])

    async def use(token: str, password: str = "another horse 2") -> int:  # noqa: S107
        r = await client().post("/api/auth/reset", json={"token": token, "password": password})
        return r.status_code

    assert await use(old["token"]) == 404  # a newer one replaced it
    assert await use(link["token"], "short") == 400
    assert (await ada.get("/api/me")).status_code == 200  # nothing changes until it is used
    assert [await use(link["token"]) for _ in range(2)] == [204, 404]
    assert (await ada.get("/api/me")).status_code == 401
    assert (await _sign_in(client, ada.user["email"])[1]).status_code == 401
    assert (await _sign_in(client, ada.user["email"], "another horse 2")[1]).status_code == 200

    late = (await admin.post(path, json={"password": PASSWORD})).json()["token"]
    await _run(app, "UPDATE password_resets SET expires_at = now() - interval '1 second'")
    assert await use(late) == 404


@pytest.mark.parametrize("meanwhile", ["password_hash = 'changed'", "disabled_at = now()"])
async def test_a_sign_in_under_way_does_not_outlive_a_change(app, client, signed_up, monkeypatch, meanwhile):
    """Checking a password takes a moment, or ten seconds in a rush. The account may change in it."""
    ada = await signed_up()

    async def slow(*args):
        right = await verify_password(*args)
        await _run(app, f"UPDATE users SET {meanwhile} WHERE id = %s", ada.user["id"])
        return right

    monkeypatch.setattr("triage.api.auth.verify_password", slow)
    assert (await _sign_in(client, ada.user["email"])[1]).status_code == 401
    assert len(await _run(app, "SELECT 1 FROM sessions WHERE user_id = %s", ada.user["id"])) == 1


async def test_giving_access_or_money_asks_for_the_password(app, admin, shop, signed_up):
    """A session someone got hold of must not turn into something that outlasts it."""
    bob = f"/api/admin/users/{(await signed_up('Bob')).user['id']}"
    ws = shop.ws.replace("/api/", "/api/admin/")
    for path, less, more in (
        (bob, {"live_runs": False}, {"live_runs": True}),
        (bob, {"disabled": True}, {"disabled": False}),
        (ws, {"ai_daily_cap_usd": "1.00"}, {"ai_daily_cap_usd": "1.01"}),
        (ws, {"ai_paused": True}, {"ai_paused": False}),
    ):
        assert (await admin.patch(path, json=less)).status_code == 200
        before = (await admin.get(path)).json()
        for given in ({}, {"password": "wrong again"}):
            app.state.limits.confirm.most += 1
            r = await admin.patch(path, json=more | given)
            assert (r.status_code, r.json()["error"]["type"]) == (403, "wrong_password"), more
        assert (await admin.get(path)).json() == before
        assert (await admin.patch(path, json=more | {"password": PASSWORD})).status_code == 200


@pytest.mark.parametrize("how", ["disabled", "live_runs", "delete"])
async def test_an_account_shut_out_can_not_go_on_sending(app, admin, shop, signed_up, how):
    bob = await join(shop, signed_up, "admin")
    path, again = f"/api/admin/users/{bob.user['id']}", {"password": PASSWORD}
    await admin.patch(path, json={"live_runs": True, **again})
    tokens = {
        c: (await c.post(f"{shop.ws}/ingest-tokens", json={"name": n})).json()["token"]
        for c, n in ((bob, "Bob's"), (shop, "Ada's"))
    }

    async def send(c) -> int:
        headers = {"authorization": f"Bearer {tokens[c]}", "content-type": "application/x-protobuf"}
        return (await bob.post("/v1/logs", content=b"", headers=headers)).status_code

    assert [await send(c) for c in (bob, shop)] == [200, 200]
    if how == "delete":
        assert (await admin.post(f"{path}/delete", json=again)).status_code == 204
    else:
        assert (await admin.patch(path, json={how: how == "disabled"})).status_code == 200
    assert [await send(c) for c in (bob, shop)] == [401, 200]
    # The team that used it can see why it stopped.
    entries = (await shop.get(f"{shop.ws}/audit-log")).json()["entries"]
    assert ("site.token_revoked", {"name": "Bob's"}) in [(e["action"], e["detail"]) for e in entries]


async def test_a_site_admin_is_made_only_after_a_look_at_the_account(app, client, admin, signed_up):
    """Addresses aren't verified, so whoever runs the command has to know the account by when it was made."""
    ada, asked = await signed_up(), []
    async with app.state.pool.connection() as conn:
        with pytest.raises(SystemExit, match="Nothing was changed"):
            await site_admin.run(conn, "grant", ada.user["email"], ask=lambda q: asked.append(q) or "no")
    assert ada.user["email"] in asked[0]
    assert re.search(r"made \d+ \w+ \d{4}, \d\d:\d\d UTC", asked[0])
    assert (await ada.get("/api/me")).json()["user"]["is_site_admin"] is False

    # What let someone into the plain account must not let them into a site admin's.
    path = f"/api/admin/users/{ada.user['id']}/reset-link"
    link = (await admin.post(path, json={"password": PASSWORD})).json()["token"]
    await _grant(app, ada)
    assert (await ada.get("/api/me")).status_code == 401
    r = await client().post("/api/auth/reset", json={"token": link, "password": "another horse 2"})
    assert r.status_code == 404


async def test_what_can_not_be_undone_asks_for_the_password(app, admin, shop):
    app.state.limits.confirm.most = 4
    user = f"/api/admin/users/{shop.user['id']}"
    ws = shop.ws.replace("/api/", "/api/admin/")
    for path in (f"{user}/reset-link", f"{user}/delete", f"{ws}/delete"):
        assert (await admin.post(path, json={})).status_code == 400
        r = await admin.post(path, json={"password": "wrong again"})
        assert (r.status_code, r.json()["error"]["type"]) == (403, "wrong_password")
    assert (await shop.get(shop.ws)).status_code == 200
    # Whoever finds the admin's screen open can't try passwords for long.
    codes = [
        (await admin.post(f"{ws}/delete", json={"password": p})).status_code for p in ("wrong", PASSWORD)
    ]
    assert codes == [403, 429]


async def test_deleting_an_account(app, admin, shop, signed_up, incident):  # noqa: F811
    bob = await join(shop, signed_up, "admin")
    own = (await bob.post("/api/workspaces", json={"name": "Bob's own"})).json()["id"]
    path, again = "/api/admin/users/", {"password": PASSWORD}
    r = await admin.post(f"{path}{shop.user['id']}/delete", json=again)
    assert (r.status_code, r.json()["error"]["type"]) == (409, "last_owner")
    assert "Shop" in r.json()["error"]["message"]

    await shop.post(f"{shop.ws}/incidents/{incident['id']}/comments", json={"body": "Hello"})
    await bob.post(f"{shop.ws}/incidents/{incident['id']}/comments", json={"body": "On it"})
    assert (await admin.post(f"{path}{bob.user['id']}/delete", json=again)).status_code == 204
    assert (await bob.get("/api/me")).status_code == 401
    left = await _run(app, "SELECT id FROM workspaces")
    assert own not in [str(w["id"]) for w in left] and len(left) == 1
    # The team keeps its record, and can see why someone is gone.
    comments = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()["comments"]
    assert [(c["body"], c["author"]) for c in comments] == [("Hello", "Ada"), ("On it", None)]
    entry = (await shop.get(f"{shop.ws}/audit-log")).json()["entries"][0]
    assert (entry["action"], entry["detail"]) == ("site.account_deleted", {"name": "admin"})

    # Alone in it now, so it goes along.
    assert (await admin.post(f"{path}{shop.user['id']}/delete", json=again)).status_code == 204
    assert await _run(app, "SELECT id FROM workspaces") == []
    entries = (await admin.get("/api/admin/history")).json()["entries"]
    assert [(e["target"], e["detail"]) for e in entries[:2]] == [
        (shop.user["email"], {"workspaces": ["Shop"]}),
        (bob.user["email"], {"workspaces": ["Bob's own"]}),
    ]


async def test_a_paused_workspace_runs_nothing(app, admin, shop, incident):  # noqa: F811
    start = f"{shop.ws}/incidents/{incident['id']}/investigations"
    assert (await shop.post(start)).status_code == 201
    ws = shop.ws.replace("/api/", "/api/admin/")
    r = await admin.patch(ws, json={"ai_paused": True, "ai_daily_cap_usd": "0.50"})
    assert (r.json()["ai_paused"], Decimal(r.json()["ai_daily_cap_usd"])) == (True, Decimal("0.50"))
    # What was waiting already is stopped too, before it costs anything.
    model = Model()
    assert await investigate_next(app.state.pool, model.client, MODEL)
    detail = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    assert detail["investigations"][0]["status"] == "failed" and model.requests == []
    assert "paused" in detail["investigations"][0]["reason"]
    r = await shop.post(start)
    assert (r.status_code, r.json()["error"]["type"]) == (409, "ai_paused")
    # The workspace's own admins see what was done to them, and can't undo the pause.
    entry = (await shop.get(f"{shop.ws}/audit-log")).json()["entries"][0]
    assert (entry["action"], entry["actor"]) == ("site.workspace_updated", None)
    assert entry["detail"] == {"ai_paused": "True", "ai_daily_cap_usd": "0.50"}
    await shop.patch(shop.ws, json={"ai_paused": False, "ai_daily_cap_usd": "3.00"})
    assert (await shop.post(start)).status_code == 409
    await admin.patch(ws, json={"ai_paused": False, "password": PASSWORD})
    assert (await shop.post(start)).status_code == 201


async def test_deleting_a_workspace(app, client, admin, shop, visitor, demo):  # noqa: F811
    ws, again = shop.ws.replace("/api/", "/api/admin/"), {"password": PASSWORD}
    kept = demo.replace("/api/", "/api/admin/")
    assert (await admin.patch(kept, json={"ai_paused": True})).status_code == 409
    assert (await admin.post(f"{kept}/delete", json=again)).status_code == 409
    assert (await admin.post(f"{ws}/delete", json=again)).status_code == 204
    assert (await shop.get("/api/me")).json()["workspaces"] == [
        {"id": demo.split("/")[-1], "name": "Demo", "role": "viewer", "is_demo": True}
    ]
    assert await _run(app, "SELECT 1 FROM spans") == []
    assert (await _history(admin))[0] == (admin.user["email"], "workspace.deleted", "Shop")
    assert (await admin.post(f"{ws}/delete", json=again)).status_code == 404


async def test_the_overview(app, admin, shop, incident):  # noqa: F811
    await shop.post(f"{shop.ws}/incidents/{incident['id']}/investigations")
    before = (await admin.get("/api/admin/overview")).json()
    assert before["worker"] == {"at": None, "running": False, "investigates": None, "daily_cap_usd": None}
    assert (before["investigations"]["waiting"], before["accounts"]["total"]) == (1, 2)
    assert before["database"]["bytes"] > 1_000_000 and before["database"]["limit_bytes"] is None

    await worker.beat(app.state.pool, replace(app.state.settings, ai_daily_cap_usd=Decimal(5)))
    await _run(
        app,
        "UPDATE investigations SET status = 'failed', started_at = now(), finished_at = now(),"
        " cost_usd = 0.25, reason = 'The model''s API could not be reached.'",
    )
    now = (await admin.get("/api/admin/overview")).json()
    assert now["worker"]["running"] is True and now["worker"]["investigates"] is False
    assert (Decimal(now["worker"]["daily_cap_usd"]), Decimal(now["spent_today_usd"])) == (5, Decimal("0.25"))
    [failed] = now["investigations"]["failed"]
    assert (failed["workspace"], failed["reason"]) == ("Shop", "The model's API could not be reached.")
    await _run(app, "UPDATE worker_beat SET at = now() - interval '2 minutes'")
    assert (await admin.get("/api/admin/overview")).json()["worker"]["running"] is False


async def test_the_history_in_pages(app, admin, signed_up):
    ada = await signed_up()
    for off in (True, False):
        await admin.patch(f"/api/admin/users/{ada.user['id']}", json={"disabled": off, "password": PASSWORD})
    first = (await admin.get("/api/admin/history", params={"limit": 2})).json()
    rest = await admin.get("/api/admin/history", params={"cursor": first["next_cursor"]})
    actions = [e["action"] for e in first["entries"] + rest.json()["entries"]]
    assert actions == ["user.enabled", "user.disabled", "admin.granted"]


async def test_the_daily_cleanup_needs_its_secret(app, client, signed_up):
    await signed_up()
    await _run(app, "UPDATE sessions SET expires_at = now() - interval '1 second'")

    async def call(secret: str | None) -> int:
        headers = {"authorization": f"Bearer {secret}"} if secret is not None else {}
        return (await client().get("/api/cleanup", headers=headers)).status_code

    assert [await call(s) for s in (None, "None", "")] == [404] * 3  # no secret is set
    app.state.settings = replace(app.state.settings, cron_secret="s3cret-é")
    assert [await call(s) for s in (None, "", "wrong")] == [404] * 3
    assert len(await _run(app, "SELECT 1 FROM sessions")) == 1
    app.state.settings = replace(app.state.settings, cron_secret="s3cret")
    assert await call("s3cret") == 200
    assert await _run(app, "SELECT 1 FROM sessions") == []


async def test_the_command_line_makes_a_link_for_a_forgotten_password(app, client, admin, capsys):
    async with app.state.pool.connection() as conn:
        await site_admin.run(conn, "reset", admin.user["email"], "https://triage.example")
    link = capsys.readouterr().out.strip().splitlines()[-1]
    assert link.startswith("https://triage.example/reset#")
    body = {"token": link.split("#")[1], "password": "another horse 2"}
    assert (await client().post("/api/auth/reset", json=body)).status_code == 204
    assert (await _sign_in(client, admin.user["email"], "another horse 2")[1]).status_code == 200
