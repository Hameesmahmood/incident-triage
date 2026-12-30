"""The agent's loop, run by the real Anthropic client against scripted answers. Nothing here is paid for."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import anthropic
import httpx2
import pytest

from tests.telemetry import Telemetry
from triage.agent import loop
from triage.investigator import investigate_next

MODEL = "claude-sonnet-5-6"
USAGE = {
    "input_tokens": 100,
    "cache_creation_input_tokens": 1000,
    "cache_read_input_tokens": 2000,
    "output_tokens": 50,
}
# 100 at $2, 1,000 at $2.50, 2,000 at $0.10 and 50 at $10 per million tokens.
COST = 0.0034
SEARCH = {"query": None, "service": None, "min_severity": "error", "start": None, "end": None, "limit": None}
DIAGNOSIS = {
    "category": "bad_deploy",
    "summary": "Release 1.5.0 raises KeyError.",
    "evidence": [{"ref": "L1", "shows": "the error"}],
    "confidence": "high",
    "suggested_fix": "Roll back to 1.4.0.",
}


def says(*content, stop="tool_use") -> dict:
    return {"content": list(content), "stop_reason": stop}


def uses(name: str, args: dict, id="toolu_1") -> dict:
    return {"type": "tool_use", "id": id, "name": name, "input": args}


class Model:
    """Answers each request with the next scripted reply and keeps what was asked."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.client = anthropic.AsyncAnthropic(
            api_key="test",
            max_retries=0,
            http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(self._answer)),
        )

    def _answer(self, request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            error = {"type": "error", "error": {"type": "api_error", "message": "Something broke"}}
            return httpx2.Response(reply, json=error)
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "stop_sequence": None,
            "usage": USAGE,
        }
        return httpx2.Response(200, json=message | reply)


@pytest.fixture
async def incident(app, shop):
    """A real incident, opened by the detector and queued for investigation."""
    from triage.detector import detect_all

    now = datetime.now(UTC)
    await shop.patch(shop.ws, json={"auto_investigate": True})
    t = Telemetry()
    for i in range(20):
        trace, _ = t.span(now - timedelta(seconds=i + 1), error="500")
        t.log(
            now - timedelta(seconds=i + 1),
            "Checkout broke",
            severity="error",
            trace=trace,
            exception__type="KeyError",
        )
    await t.send(shop)
    await detect_all(app.state.pool, now)
    [found] = (await shop.get(f"{shop.ws}/incidents")).json()["incidents"]
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE investigations SET not_before = now()")
    return found


async def run(app, shop, model: Model) -> dict:
    assert await investigate_next(app.state.pool, model.client, MODEL)
    [found] = (await shop.get(f"{shop.ws}/incidents")).json()["incidents"]
    incident = (await shop.get(f"{shop.ws}/incidents/{found['id']}")).json()
    newest = incident["investigations"][0]
    return (await shop.get(f"{shop.ws}/investigations/{newest['id']}")).json()


async def test_a_run_from_first_look_to_diagnosis(app, shop, incident):
    thought = {"type": "thinking", "thinking": "Errors first.", "signature": "abc"}
    model = Model(says(thought, uses("search_logs", SEARCH)), says(uses("submit_diagnosis", DIAGNOSIS)))
    result = await run(app, shop, model)

    assert (result["status"], result["category"], result["confidence"]) == ("diagnosed", "bad_deploy", "high")
    [evidence] = result["evidence"]
    assert (evidence["ref"], evidence["kind"], evidence["shows"]) == ("L1", "log", "the error")
    assert [(s["n"], s["kind"], s["tool"]) for s in result["steps"]] == [
        (1, "note", None),
        (2, "tool", "search_logs"),
        (3, "tool", "submit_diagnosis"),
    ]
    assert result["steps"][0]["output"] == "Errors first."
    assert "KeyError" in result["steps"][1]["output"]
    assert (result["input_tokens"], result["cache_read_tokens"], result["output_tokens"]) == (200, 4000, 100)
    assert float(result["cost_usd"]) == pytest.approx(2 * COST)

    first, second = model.requests
    assert "Requests to shop-api are failing" in json.dumps(first["messages"])
    # The incident's facts are not in the system prompt, which must stay the same for the cache to hit.
    assert "shop-api" not in json.dumps(first["system"])
    assert (first["system"], first["tools"]) == (second["system"], second["tools"])
    assert second["messages"][: len(first["messages"])] == first["messages"]
    assert second["messages"][1]["content"][0] == thought
    assert second["messages"][-1]["content"][0]["tool_use_id"] == "toolu_1"
    # Later polls ask only for what is new.
    later = (await shop.get(f"{shop.ws}/investigations/{result['id']}?after_step=2")).json()
    assert [s["n"] for s in later["steps"]] == [3]


async def test_made_up_evidence_is_sent_back(app, shop, incident):
    model = Model(
        says(uses("submit_diagnosis", DIAGNOSIS)),
        says(uses("search_logs", SEARCH)),
        says(uses("submit_diagnosis", DIAGNOSIS)),
    )
    result = await run(app, shop, model)
    refused = model.requests[1]["messages"][-1]["content"][0]
    assert refused["is_error"] and "L1" in refused["content"]
    assert result["status"] == "diagnosed"


async def test_the_model_may_say_it_does_not_know(app, shop, incident):
    unsure = {**DIAGNOSIS, "category": "inconclusive", "evidence": [], "confidence": "low"}
    result = await run(app, shop, Model(says(uses("submit_diagnosis", unsure))))
    assert (result["status"], result["category"]) == ("inconclusive", None)
    assert result["summary"] == DIAGNOSIS["summary"]


async def test_a_run_without_an_answer_is_inconclusive(app, shop, incident):
    talk = says({"type": "text", "text": "Probably the deploy."}, stop="end_turn")
    model = Model(talk, talk, talk)
    result = await run(app, shop, model)
    assert result["status"] == "inconclusive" and "without submitting" in result["reason"]
    assert result["category"] is None


async def test_the_tool_limit(app, shop, incident, monkeypatch):
    monkeypatch.setattr(loop, "MAX_TOOL_CALLS", 2)
    look = uses("search_logs", SEARCH)
    model = Model(
        says(look, look | {"id": "b"}, look | {"id": "c"}), says(uses("submit_diagnosis", DIAGNOSIS))
    )
    result = await run(app, shop, model)
    answers = [b for b in model.requests[1]["messages"][-1]["content"] if b["type"] == "tool_result"]
    assert [a.get("is_error", False) for a in answers] == [False, False, True]
    assert result["status"] == "diagnosed"


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
async def test_tools_in_a_cut_off_answer_are_not_run(app, shop, incident, stop):
    result = await run(app, shop, Model(says(uses("submit_diagnosis", DIAGNOSIS), stop=stop)))
    assert result["status"] == "inconclusive" and result["reason"]
    assert result["category"] is None
    assert float(result["cost_usd"]) == pytest.approx(COST)


async def test_an_answer_that_broke_the_schema_is_asked_for_again_and_still_paid_for(app, shop, incident):
    broken = says(uses("search_logs", {}), stop="schema_enforcement_failed")
    model = Model(broken, says(uses("search_logs", SEARCH)), says(uses("submit_diagnosis", DIAGNOSIS)))
    result = await run(app, shop, model)
    assert model.requests[1] == model.requests[0]
    assert result["status"] == "diagnosed"
    assert float(result["cost_usd"]) == pytest.approx(3 * COST)


async def test_an_api_error_fails_the_run_and_says_so(app, shop, incident):
    result = await run(app, shop, Model(says(uses("search_logs", SEARCH)), 500))
    assert result["status"] == "failed" and "Something broke" in result["reason"]
    assert float(result["cost_usd"]) == pytest.approx(COST)


async def test_the_daily_cap_stops_a_run_before_it_spends(app, shop, incident):
    await shop.patch(shop.ws, json={"ai_daily_cap_usd": "0.01"})
    model = Model()
    result = await run(app, shop, model)
    assert result["status"] == "failed" and "daily" in result["reason"]
    assert model.requests == []


async def test_the_whole_apps_cap_stops_a_run_before_it_starts(app, shop, incident):
    model = Model()
    spent = Decimal("1.00")
    async with app.state.pool.connection() as conn:
        # Another workspace spent this today, and more yesterday.
        other = await (
            await conn.execute("INSERT INTO workspaces (name) VALUES ('x') RETURNING id")
        ).fetchone()
        for days, cost in ((0, spent), (1, Decimal(50))):
            await conn.execute(
                "WITH i AS (INSERT INTO incidents (workspace_id, title, severity, opened_at, last_signal_at)"
                " VALUES (%(ws)s, 'x', 'minor', now(), now()) RETURNING id)"
                " INSERT INTO investigations"
                " (workspace_id, incident_id, status, window_start, started_at, cost_usd) SELECT"
                " %(ws)s, id, 'diagnosed', now(), now() - %(days)s * interval '1 day', %(cost)s FROM i",
                {"ws": other["id"], "days": days, "cost": cost},
            )
    cap = spent + loop.MAX_COST - Decimal("0.01")
    assert await investigate_next(app.state.pool, model.client, MODEL, cap)
    found = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    [run] = found["investigations"]
    assert (run["status"], run["cost_usd"]) == ("failed", 0) and f"${cap}" in run["reason"]
    assert found["events"][-1]["kind"] == "investigated"
    # It is over, so it can be asked for again, and with room to spend it runs.
    assert (await shop.post(f"{shop.ws}/incidents/{incident['id']}/investigations")).status_code == 201
    model.replies.append(
        says(uses("submit_diagnosis", DIAGNOSIS | {"category": "inconclusive", "evidence": []}))
    )
    assert await investigate_next(app.state.pool, model.client, MODEL, spent + loop.MAX_COST)
    assert len(model.requests) == 1


async def test_the_deadline(app, shop, incident, monkeypatch):
    monkeypatch.setattr(loop, "DEADLINE_SECONDS", 0)
    result = await run(app, shop, Model())
    assert result["status"] == "inconclusive" and "time" in result["reason"]


async def test_an_abandoned_run_is_failed_and_not_paid_for_twice(app, shop, incident):
    async with app.state.pool.connection() as conn:
        await conn.execute(
            "UPDATE investigations SET status = 'running', started_at = now() - interval '1 hour'"
        )
    assert not await investigate_next(app.state.pool, Model().client, MODEL)
    detail = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    assert detail["investigations"][0]["status"] == "failed"
    assert detail["events"][-1]["kind"] == "investigated"
