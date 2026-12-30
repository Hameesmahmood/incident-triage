"""The hosted demo: anyone may look, nobody may change it, and nobody's address shows."""

import json
import lzma
import subprocess
import sys

import pytest

from tests.test_incidents import join
from triage import seed_demo

WS = "0e9a1c5e-0000-4000-8000-000000000001"
INCIDENT = "0e9a1c5e-0000-4000-8000-000000000002"
ROWS = [
    ("workspaces", {"id": WS, "name": "Demo", "is_demo": True, "keep_telemetry": True}),
    (
        "incidents",
        {
            "id": INCIDENT,
            "workspace_id": WS,
            "title": "Requests to shop-api are failing",
            "severity": "major",
            "opened_at": "2026-12-23T10:50:49Z",
            "last_signal_at": "2026-12-23T10:52:29Z",
        },
    ),
    ("incident_events", {"incident_id": INCIDENT, "at": "2026-12-23T10:50:49Z", "kind": "opened"}),
]


@pytest.fixture
async def demo(app, tmp_path):
    path = tmp_path / "demo.jsonl.xz"
    with lzma.open(path, "wt") as f:
        f.writelines(f"{table} {json.dumps(row)}\n" for table, row in ROWS)
    for _ in range(2):  # a second run changes nothing
        async with app.state.pool.connection() as conn:
            await seed_demo.seed(conn, path)
    return f"/api/workspaces/{WS}"


@pytest.fixture
async def visitor(client, demo):
    c = client()
    assert (await c.get("/api/auth/demo")).json() == {"available": True}
    assert (await c.post("/api/auth/demo")).status_code == 204
    return c


async def test_without_demo_data_there_is_no_demo(client):
    c = client()
    assert (await c.get("/api/auth/demo")).json() == {"available": False}
    assert (await c.post("/api/auth/demo")).status_code == 404


async def test_a_visitor_sees_the_demo(visitor, demo, shop):
    me = (await visitor.get("/api/me")).json()
    assert me["user"]["is_visitor"]
    assert me["workspaces"] == [{"id": WS, "name": "Demo", "role": "viewer", "is_demo": True}]
    [found] = (await visitor.get(f"{demo}/incidents")).json()["incidents"]
    assert found["id"] == INCIDENT
    assert (await visitor.get(f"{shop.ws}/incidents")).status_code == 404


async def test_the_demo_that_ships_opens(app, client):
    async with app.state.pool.connection() as conn:
        assert await seed_demo.seed(conn)
    visitor = client()
    assert (await visitor.post("/api/auth/demo")).status_code == 204
    ws = (await visitor.get("/api/me")).json()["workspaces"][0]["id"]
    incidents = (await visitor.get(f"/api/workspaces/{ws}/incidents")).json()["incidents"]
    assert len(incidents) == 11
    days = set()
    for incident in incidents:
        path = f"/api/workspaces/{ws}/incidents/{incident['id']}"
        detail, activity = [(await visitor.get(p)).json() for p in (path, f"{path}/activity")]
        assert detail["investigations"][0]["feedback"] is not None
        assert activity["services"]
        # Each failure has a day of its own. Next to another one, its chart would contradict its diagnosis.
        assert incident["opened_at"][:10] not in days
        days.add(incident["opened_at"][:10])


async def test_a_visitor_can_not_change_anything(app, visitor):
    # From the app's own list of routes, so a new one is covered without editing this.
    unsafe = [
        (method.upper(), path.replace("{ws}", WS))
        for path, ops in app.openapi()["paths"].items()
        for method in ops
        if method != "get" and path.startswith("/api/") and not path.startswith("/api/auth/")
    ]
    assert len(unsafe) >= 15
    for method, path in unsafe:
        r = await visitor.request(method, path, json={})
        assert (r.status_code, r.json()["error"]["type"]) == (403, "read_only"), (method, path)
    assert (await visitor.post("/api/auth/logout")).status_code == 204
    assert (await visitor.get("/api/me")).status_code == 401


async def test_an_account_sees_the_demo_after_its_own_and_only_as_a_viewer(shop, demo):
    mine = (await shop.get("/api/me")).json()["workspaces"]
    assert [(w["name"], w["role"]) for w in mine] == [("Shop", "owner"), ("Demo", "viewer")]
    r = await shop.post(f"{demo}/incidents/{INCIDENT}/comments", json={"body": "hello"})
    assert (r.status_code, r.json()["error"]["type"]) == (403, "forbidden")
    # Looking doesn't make anyone a member, so nobody shows up in front of strangers.
    assert (await shop.get(f"{demo}/members")).json() == []


async def test_only_admins_see_addresses(shop, signed_up):
    responder = await join(shop, signed_up, "responder")
    theirs = {m["name"]: m["email"] for m in (await responder.get(f"{shop.ws}/members")).json()}
    assert theirs == {"Ada": None, "responder": responder.user["email"]}
    owners = {m["name"]: m["email"] for m in (await shop.get(f"{shop.ws}/members")).json()}
    assert owners == {"Ada": shop.user["email"], "responder": responder.user["email"]}


def test_a_host_without_a_key_never_loads_the_sdk():
    # It is most of what the app loads, and a small free host takes a minute over it.
    code = "import sys, triage.app; sys.exit('anthropic' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
