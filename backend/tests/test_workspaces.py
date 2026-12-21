from psycopg import AsyncConnection


async def _workspace(c) -> str:
    r = await c.post("/api/workspaces", json={"name": "Ops"})
    assert r.status_code == 201 and r.json()["role"] == "owner"
    return r.json()["id"]


async def _join(owner, other, ws: str, role: str) -> None:
    token = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": role})).json()["token"]
    r = await other.post(f"/api/invites/{token}/accept")
    assert r.status_code == 200, r.text


async def test_outsiders_get_404_everywhere(signed_up):
    owner, outsider = await signed_up(), await signed_up("Eve")
    ws = await _workspace(owner)
    for method, path, body in [
        ("GET", f"/api/workspaces/{ws}", None),
        ("PATCH", f"/api/workspaces/{ws}", {"name": "mine"}),
        ("GET", f"/api/workspaces/{ws}/members", None),
        ("POST", f"/api/workspaces/{ws}/invites", {"role": "viewer"}),
        ("DELETE", f"/api/workspaces/{ws}/members/{owner.user['id']}", None),
    ]:
        r = await outsider.request(method, path, json=body)
        assert (r.status_code, r.json()["error"]["type"]) == (404, "not_found"), (method, path)


async def test_invite_is_single_use_and_revocable(signed_up):
    owner, bob, carol = await signed_up(), await signed_up("Bob"), await signed_up("Carol")
    ws = await _workspace(owner)
    token = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": "responder"})).json()["token"]
    assert (await bob.post(f"/api/invites/{token}/accept")).json()["role"] == "responder"
    r = await carol.post(f"/api/invites/{token}/accept")
    assert (r.status_code, r.json()["error"]["type"]) == (404, "invite_invalid")

    second = (await owner.post(f"/api/workspaces/{ws}/invites", json={"role": "viewer"})).json()
    assert (await owner.delete(f"/api/workspaces/{ws}/invites/{second['id']}")).status_code == 204
    assert (await carol.post(f"/api/invites/{second['token']}/accept")).status_code == 404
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
