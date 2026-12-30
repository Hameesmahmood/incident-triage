from dataclasses import replace


async def test_signup_starts_a_session(client):
    c = client()
    r = await c.post(
        "/api/auth/signup", json={"email": "Ada@Example.com", "name": "Ada", "password": "correct horse 1"}
    )
    assert r.status_code == 201
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    me = (await c.get("/api/me")).json()
    assert me["user"]["email"] == "ada@example.com"
    assert me["workspaces"] == []


async def test_signup_rejects_duplicates_and_weak_passwords(client):
    c = client()
    body = {"email": "a@example.com", "name": "A", "password": "correct horse 1"}
    assert (await c.post("/api/auth/signup", json=body)).status_code == 201
    r = await client().post("/api/auth/signup", json={**body, "email": "A@example.com"})
    assert (r.status_code, r.json()["error"]["type"]) == (409, "email_taken")
    r = await client().post("/api/auth/signup", json={**body, "email": "b@example.com", "password": "short"})
    assert r.status_code == 400
    assert r.json()["error"]["fields"][0]["field"] == "password"


async def test_nobody_can_sign_up_as_a_listed_account(app, client):
    # Addresses aren't checked by email, so whoever took a listed one first would get what it may do.
    original = app.state.settings
    body = {"name": "A", "password": "correct horse 1"}
    try:
        app.state.settings = replace(original, live_run_emails=frozenset(["ada@example.com"]))
        r = await client().post("/api/auth/signup", json={**body, "email": "Ada@example.com"})
        assert (r.status_code, r.json()["error"]["type"]) == (409, "email_taken")
        r = await client().post("/api/auth/signup", json={**body, "email": "bob@example.com"})
        assert r.status_code == 201
    finally:
        app.state.settings = original


async def test_login_gives_one_answer_for_wrong_password_and_unknown_email(client):
    await client().post(
        "/api/auth/signup", json={"email": "a@example.com", "name": "A", "password": "correct horse 1"}
    )
    wrong = await client().post("/api/auth/login", json={"email": "a@example.com", "password": "nope nope 1"})
    unknown = await client().post(
        "/api/auth/login", json={"email": "z@example.com", "password": "nope nope 1"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    ok = client()
    r = await ok.post("/api/auth/login", json={"email": "A@example.com", "password": "correct horse 1"})
    assert r.status_code == 200
    assert (await ok.get("/api/me")).status_code == 200


async def test_logout_ends_the_session(signed_up):
    c = await signed_up()
    token = c.cookies["session"]
    assert (await c.post("/api/auth/logout")).status_code == 204
    c.cookies.set("session", token)  # replaying the old cookie must not work
    r = await c.get("/api/me")
    assert (r.status_code, r.json()["error"]["type"]) == (401, "unauthenticated")


async def test_state_changes_need_the_csrf_header(signed_up):
    c = await signed_up()
    r = await c.post("/api/workspaces", json={"name": "Ops"}, headers={"x-requested-with": ""})
    assert (r.status_code, r.json()["error"]["type"]) == (403, "csrf")
    assert (await c.get("/api/me")).status_code == 200  # reads don't need it


def test_request_transaction_commits_before_the_response():
    # With FastAPI's default scope the commit runs after the response is sent, so a client could use a
    # new session cookie before the session exists. In-process tests can't see that race; this pins it.
    from triage.auth import Db

    assert Db.__metadata__[0].scope == "function"


async def test_no_answer_is_kept_by_a_cache_on_the_way(signed_up):
    user = await signed_up()
    for path in ("/api/me", "/api/nothing-here"):
        assert (await user.get(path)).headers["cache-control"] == "no-store"
