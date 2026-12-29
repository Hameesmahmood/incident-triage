import asyncio

from psycopg import AsyncConnection


async def _workspace(c) -> str:
    r = await c.post("/api/workspaces", json={"name": "Ops"})
    assert r.status_code == 201 and r.json()["role"] == "owner"
    return r.json()["id"]


async def _join(owner, other, ws: str, role: str) -> None:
    token = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": role})).json()["token"]
    r = await other.post("/api/invites/accept", json={"token": token})
    assert r.status_code == 200, r.text


async def test_outsiders_get_404_on_every_workspace_route(app, signed_up):
    owner, outsider = await signed_up(), await signed_up("Eve")
    ws = await _workspace(owner)
    some_id = owner.user["id"]
    # Built from the app's OpenAPI paths, so a new workspace route is covered without editing this test.
    routes = [
        (method.upper(), path)
        for path, ops in app.openapi()["paths"].items()
        if "{ws}" in path
        for method in ops
    ]
    assert len(routes) >= 8
    for method, path in routes:
        url = path.replace("{ws}", ws).replace("{user_id}", some_id).replace("{invite_id}", some_id)
        r = await outsider.request(method, url, json={"name": "x", "role": "viewer"})
        assert (r.status_code, r.json()["error"]["type"]) == (404, "not_found"), (method, path)


async def test_blank_names_are_rejected(signed_up):
    c = await signed_up()
    assert (await c.post("/api/workspaces", json={"name": "   "})).status_code == 400


async def test_invite_is_single_use_and_revocable(signed_up):
    owner, bob, carol = await signed_up(), await signed_up("Bob"), await signed_up("Carol")
    ws = await _workspace(owner)
    token = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": "responder"})).json()["token"]
    assert (await bob.post("/api/invites/accept", json={"token": token})).json()["role"] == "responder"
    r = await carol.post("/api/invites/accept", json={"token": token})
    assert (r.status_code, r.json()["error"]["type"]) == (404, "invite_invalid")

    second = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": "viewer"})).json()
    assert (await owner.delete(f"/api/workspaces/{ws}/invites/{second['id']}")).status_code == 204
    assert (await carol.post("/api/invites/accept", json={"token": second["token"]})).status_code == 404
    roles = {m["name"]: m["role"] for m in (await owner.get(f"/api/workspaces/{ws}/members")).json()}
    assert roles == {"Ada": "owner", "Bob": "responder"}


async def test_roles_limit_what_members_can_do(signed_up):
    owner, admin, viewer = await signed_up(), await signed_up("Adm"), await signed_up("Vi")
    ws = await _workspace(owner)
    await _join(owner, admin, ws, "admin")
    await _join(owner, viewer, ws, "viewer")

    r = await viewer.patch(f"/api/workspaces/{ws}", json={"name": "x"})
    assert (r.status_code, r.json()["error"]["type"]) == (403, "forbidden")
    r = await admin.patch(f"/api/workspaces/{ws}", json={"ai_daily_cap_usd": "5.50"})
    assert r.json()["ai_daily_cap_usd"] == 5.5
    # Admins manage responders and viewers, but can't create or touch admins and owners.
    assert (await admin.post(f"/api/workspaces/{ws}/invites", json={"role": "admin"})).status_code == 403
    assert (
        await admin.patch(f"/api/workspaces/{ws}/members/{viewer.user['id']}", json={"role": "responder"})
    ).status_code == 200
    assert (
        await admin.patch(f"/api/workspaces/{ws}/members/{viewer.user['id']}", json={"role": "admin"})
    ).status_code == 403
    assert (await admin.delete(f"/api/workspaces/{ws}/members/{owner.user['id']}")).status_code == 403
    # Anyone may leave.
    assert (await viewer.delete(f"/api/workspaces/{ws}/members/{viewer.user['id']}")).status_code == 204


async def test_a_workspace_always_keeps_an_owner(signed_up):
    owner, bob = await signed_up(), await signed_up("Bob")
    ws = await _workspace(owner)
    me = owner.user["id"]
    r = await owner.patch(f"/api/workspaces/{ws}/members/{me}", json={"role": "admin"})
    assert (r.status_code, r.json()["error"]["type"]) == (409, "last_owner")
    assert (await owner.delete(f"/api/workspaces/{ws}/members/{me}")).status_code == 409

    await _join(owner, bob, ws, "admin")
    assert (
        await owner.patch(f"/api/workspaces/{ws}/members/{bob.user['id']}", json={"role": "owner"})
    ).status_code == 200
    assert (
        await owner.patch(f"/api/workspaces/{ws}/members/{me}", json={"role": "viewer"})
    ).status_code == 200


async def test_membership_changes_are_audited(signed_up, database_url):
    owner, bob = await signed_up(), await signed_up("Bob")
    ws = await _workspace(owner)
    await _join(owner, bob, ws, "viewer")
    await owner.patch(f"/api/workspaces/{ws}/members/{bob.user['id']}", json={"role": "responder"})
    async with await AsyncConnection.connect(database_url) as conn:
        rows = await (await conn.execute("SELECT action FROM audit_log ORDER BY id")).fetchall()
    assert [r[0] for r in rows] == ["invite.created", "invite.accepted", "member.role_changed"]


async def test_two_owners_cannot_demote_each_other_at_once(signed_up):
    owner, bob = await signed_up(), await signed_up("Bob")
    ws = await _workspace(owner)
    await _join(owner, bob, ws, "admin")
    await owner.patch(f"/api/workspaces/{ws}/members/{bob.user['id']}", json={"role": "owner"})

    results = await asyncio.gather(
        owner.patch(f"/api/workspaces/{ws}/members/{owner.user['id']}", json={"role": "viewer"}),
        bob.patch(f"/api/workspaces/{ws}/members/{bob.user['id']}", json={"role": "viewer"}),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    roles = [m["role"] for m in (await owner.get(f"/api/workspaces/{ws}/members")).json()]
    assert roles.count("owner") == 1


async def test_an_invite_says_what_it_is_for_before_it_is_accepted(signed_up):
    owner, guest = await signed_up(), await signed_up()
    ws = (await owner.post("/api/workspaces", json={"name": "Payments team"})).json()["id"]
    invite = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": "viewer"})).json()
    r = await guest.post("/api/invites/preview", json={"token": invite["token"]})
    inviter = (await owner.get("/api/me")).json()["user"]["name"]
    assert r.json() == {"workspace": "Payments team", "role": "viewer", "invited_by": inviter}
    # Looking doesn't use it up.
    assert (await guest.post("/api/invites/accept", json={"token": invite["token"]})).status_code == 200
    r = await guest.post("/api/invites/preview", json={"token": invite["token"]})
    assert (r.status_code, r.json()["error"]["type"]) == (404, "invite_invalid")


async def test_admins_can_read_who_changed_what(signed_up):
    owner, bob = await signed_up(), await signed_up("Bob")
    ws = await _workspace(owner)
    await _join(owner, bob, ws, "responder")
    path = f"/api/workspaces/{ws}"
    await owner.patch(f"{path}/members/{bob.user['id']}", json={"role": "viewer"})
    await owner.patch(path, json={"name": "Night shift"})

    first = (await owner.get(f"{path}/audit-log", params={"limit": 2})).json()
    assert [(e["actor"], e["action"], e["member"]) for e in first["entries"]] == [
        ("Ada", "workspace.updated", None),
        ("Ada", "member.role_changed", "Bob"),
    ]
    assert first["entries"][0]["detail"] == {"name": "Night shift"}
    rest = await owner.get(f"{path}/audit-log", params={"limit": 2, "cursor": first["next_cursor"]})
    assert [(e["actor"], e["action"]) for e in rest.json()["entries"]] == [
        ("Bob", "invite.accepted"),
        ("Ada", "invite.created"),
    ]
    assert rest.json()["next_cursor"] is None
    assert (await bob.get(f"{path}/audit-log")).status_code == 403


async def test_the_audit_log_tells_a_real_change_from_a_form_saved_as_it_was(signed_up):
    owner, bob = await signed_up(), await signed_up("Bob")
    ws = await _workspace(owner)
    await _join(owner, bob, ws, "responder")
    path = f"/api/workspaces/{ws}"
    now = (await owner.get(path)).json()
    form = {k: now[k] for k in ("name", "ai_daily_cap_usd", "auto_investigate")}
    await owner.patch(path, json=form)
    await owner.patch(path, json=form | {"ai_daily_cap_usd": "3.50"})
    token = (await owner.post(f"{path}/ingest-tokens", json={"name": "Shop"})).json()
    await owner.delete(f"{path}/ingest-tokens/{token['id']}")
    await bob.delete(f"{path}/members/{bob.user['id']}")

    left, revoked, _, updated, joined, *_ = (await owner.get(f"{path}/audit-log")).json()["entries"]
    assert (left["action"], left["actor_id"]) == ("member.removed", left["detail"]["user_id"])
    assert revoked["detail"]["name"] == "Shop"
    assert updated["detail"] == {"ai_daily_cap_usd": "3.50"}
    assert joined["action"] == "invite.accepted"
