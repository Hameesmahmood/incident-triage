import json

from tests.test_incidents import incident  # noqa: F401
from tests.test_teamwork import finished  # noqa: F401
from triage.categories import CATEGORIES


async def test_the_suite_result_says_what_it_was_measured_on(shop):
    suite = (await shop.get(f"{shop.ws}/accuracy")).json()["suite"]
    assert suite["set"] in ("dev", "test") and suite["measured_at"] and suite["commit"]
    for who in ("agent", "rules"):
        assert set(suite[who]["by_category"]) == set(CATEGORIES)
        assert suite[who]["low"] <= suite[who]["right"] / suite[who]["runs"] <= suite[who]["high"]
        assert sum(right for right, _ in suite[who]["by_category"].values()) == suite[who]["right"]


async def test_the_teams_own_verdicts(shop, finished):  # noqa: F811
    right, wrong = await finished("diagnosed", "deadlock"), await finished("diagnosed", "deadlock")
    await finished("diagnosed", "bad_deploy")
    unsure = await finished("inconclusive", None)
    for run, body in (
        (right, {"correct": True}),
        (wrong, {"correct": False, "category": "db_pool_exhausted"}),
        (unsure, {"correct": False, "category": "db_pool_exhausted"}),
    ):
        assert (await shop.put(f"{shop.ws}/investigations/{run}/feedback", json=body)).status_code == 200
    team = (await shop.get(f"{shop.ws}/accuracy")).json()["team"]
    # Counted under what it really was, as the suite is: a wrong answer belongs to the failure it missed.
    assert team["by_category"] == {"deadlock": [1, 1], "db_pool_exhausted": [0, 2]}
    assert (team["finished"], team["judged"], team["right"]) == (4, 3, 1)
    assert (team["cost_usd"], round(team["seconds"])) == (0.05, 20)


async def test_a_workspace_with_nothing_yet(shop):
    team = (await shop.get(f"{shop.ws}/accuracy")).json()["team"]
    assert team == {
        "finished": 0,
        "judged": 0,
        "right": 0,
        "by_category": {},
        "cost_usd": None,
        "seconds": None,
    }


def test_publishing_adds_up_passes(tmp_path):
    import publish

    def run(recording, correct, seconds, status="diagnosed"):
        return {
            "recording": recording, "correct": correct, "status": status, "seconds": seconds,
            "cost_usd": 0.1, "evidence": {"tied": 2, "contrast": 1, "unrelated": 1},
        }  # fmt: skip

    one = {"tied": 1, "contrast": 0, "unrelated": 0}
    files = []
    for n, answers in enumerate(([True, True], [True, False])):
        files.append(tmp_path / f"{n}.json")
        files[n].write_text(
            json.dumps(
                {
                    "set": "test", "model": "m", "started": f"2026-12-30T1{n}:00:00+00:00", "commit": "abc",
                    "recordings": {"deadlock-1": {}, "bad_deploy-2": {}},
                    "baseline": [
                        {"recording": "deadlock-1", "category": "deadlock", "correct": True, "evidence": one},
                        {"recording": "bad_deploy-2", "category": "x", "correct": False, "evidence": one},
                    ],
                    "runs": [run("deadlock-1", answers[0], 10), run("bad_deploy-2", answers[1], 30)],
                }
            )
        )  # fmt: skip
    result = publish.condense(files)
    agent, rules = result["agent"], result["rules"]
    assert (result["set"], result["recordings"], result["passes"]) == ("test", 2, 2)
    assert (agent["right"], agent["runs"], agent["seconds"], agent["evidence"]["tied"]) == (3, 4, 20, 8)
    assert agent["by_category"] == {"deadlock": [2, 2], "bad_deploy": [1, 2]}
    # The rules give the same answer every time, so they count once.
    assert (rules["right"], rules["runs"], rules["evidence"]["tied"]) == (1, 2, 2)
    assert (round(agent["low"], 2), round(agent["high"], 2)) == (0.2, 0.97)
