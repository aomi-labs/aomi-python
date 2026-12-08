import pytest

from aomi.pipeline.lending import LendingPlan
from aomi.pipeline.models import Build


def plan(action="supply"):
    return LendingPlan(8453, "0x" + "11"*20, "0x" + "22"*20, "0x" + "33"*20, 1000000, action)


# ABI vectors for pool 0x11…, asset 0x22…, wallet 0x33… and 1,000,000 base units.
# Keep the expected wire calls independent of LendingPlan.calls(), which verify() uses.
def staged_build(action="supply"):
    pool = "11" * 20
    asset = "22" * 20
    wallet = "33" * 20
    amount = "0" * 58 + "0f4240"
    if action == "supply":
        calls = [
            (asset, "095ea7b3" + "0" * 24 + pool + amount),
            (pool, "617ba037" + "0" * 24 + asset + amount + "0" * 24 + wallet + "0" * 64),
        ]
    else:
        calls = [(pool, "69328dec" + "0" * 24 + asset + amount + "0" * 24 + wallet)]
    return Build.from_json({"actions": [
        {"chain_id": 8453, "from": "0x" + wallet, "to": "0x" + target,
         "value": "0", "data": "0x" + calldata}
        for target, calldata in calls
    ]})


@pytest.mark.parametrize("action", ["supply", "withdraw"])
def test_exact_plan_is_accepted(action):
    p = plan(action)
    p.verify(staged_build(action))


@pytest.mark.parametrize("field,value", [
    ("chain_id", 1), ("from", "0x"+"44"*20), ("to", "0x"+"44"*20),
    ("value", "1"), ("value", True), ("data", "0x"),
])
def test_substituted_action_is_rejected(field, value):
    p = plan()
    raw = staged_build().raw
    raw["actions"][0][field] = value
    with pytest.raises(ValueError):
        p.verify(Build.from_json(raw))


def test_unlimited_approval_and_extra_actions_are_rejected():
    p = plan()
    raw = staged_build().raw
    raw["actions"][0]["data"] = raw["actions"][0]["data"][:-64] + "f"*64
    with pytest.raises(ValueError, match="approval authority"):
        p.verify(Build.from_json(raw))
    raw = staged_build().raw
    raw["actions"].append(raw["actions"][0])
    with pytest.raises(ValueError, match="unexpected actions"):
        p.verify(Build.from_json(raw))


@pytest.mark.parametrize("amount", [0, -1, True, 2**256-1])
def test_unbounded_or_invalid_amount_is_rejected(amount):
    p = plan()
    with pytest.raises(ValueError):
        LendingPlan(p.chain_id, p.pool, p.asset, p.wallet, amount, "supply")
