from copy import deepcopy

import pytest

from aomi.pipeline.lending import LendingPlan
from aomi.pipeline.models import Build


def plan(action="supply"):
    return LendingPlan(8453, "0x" + "11"*20, "0x" + "22"*20, "0x" + "33"*20, 1000000, action)


def build(p):
    return Build.from_json({"actions": [dict(call, data=call["data"]["raw"], **{"from": p.wallet}) for call in p.calls()]})


@pytest.mark.parametrize("action", ["supply", "withdraw"])
def test_exact_plan_is_accepted(action):
    p = plan(action)
    p.verify(build(p))


@pytest.mark.parametrize("field,value", [
    ("chain_id", 1), ("from", "0x"+"44"*20), ("to", "0x"+"44"*20),
    ("value", "1"), ("value", True), ("data", "0x"),
])
def test_substituted_action_is_rejected(field, value):
    p = plan()
    raw = deepcopy(build(p).raw)
    raw["actions"][0][field] = value
    with pytest.raises(ValueError):
        p.verify(Build.from_json(raw))


def test_unlimited_approval_and_extra_actions_are_rejected():
    p = plan()
    raw = deepcopy(build(p).raw)
    raw["actions"][0]["data"] = raw["actions"][0]["data"][:-64] + "f"*64
    with pytest.raises(ValueError, match="approval authority"):
        p.verify(Build.from_json(raw))
    raw = deepcopy(build(p).raw)
    raw["actions"].append(raw["actions"][0])
    with pytest.raises(ValueError, match="unexpected actions"):
        p.verify(Build.from_json(raw))


@pytest.mark.parametrize("amount", [0, -1, True, 2**256-1])
def test_unbounded_or_invalid_amount_is_rejected(amount):
    p = plan()
    with pytest.raises(ValueError):
        LendingPlan(p.chain_id, p.pool, p.asset, p.wallet, amount, "supply")
