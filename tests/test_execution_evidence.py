"""Pipeline v2 evidence must survive client parsing and the commit round trip."""
from copy import deepcopy

from aomi.pipeline import Build, Simulation


def test_bounded_deposit_preserves_authority_and_asset_identity():
    raw = {
        "version": 2, "status": "simulated", "digest": "sha256:test",
        "origin": {"app": "default", "skills": ["aave"], "operations": []},
        "expiresAt": 1800000000, "attestation": "opaque-server-attestation",
        "actions": [],
        "simulation": {
            "status": "passed",
            "balanceChanges": [{
                "account": "wallet", "asset": "usdc-contract", "amount": "1000000",
                "direction": "out", "standard": "erc20", "decimals": 6,
                "symbol": "USDC", "name": "USD Coin", "chainId": 8453,
                "counterparty": "pool", "step": 1,
            }],
            "approvals": [{
                "account": "wallet", "asset": "usdc-contract", "spender": "pool",
                "kind": "allowance", "amount": "1000000", "unlimited": False,
                "standard": "erc20", "decimals": 6, "chainId": 8453, "step": 0,
            }],
        },
    }
    original = deepcopy(raw)
    build = Build.from_json(raw)
    sim = build.simulation
    assert build.version == 2
    assert build.origin["skills"] == ["aave"]
    assert build.expires_at == 1800000000
    assert sim.passed
    assert sim.balance_changes[0].counterparty == "pool"
    assert sim.balance_changes[0].standard == "erc20"
    assert sim.balance_changes[0].step == 1
    approval = sim.approvals[0]
    assert (approval.asset, approval.spender, approval.amount) == ("usdc-contract", "pool", "1000000")
    assert approval.unlimited is False
    assert approval.chain_id == 8453
    assert build.to_json() == original


def test_unlimited_and_operator_approval_do_not_look_like_bounded_transfers():
    sim = Simulation.from_json({"status": "passed", "approvals": [
        {"kind": "allowance", "unlimited": True, "amount": str(2**256-1), "standard": "erc20"},
        {"kind": "operator", "approved": True, "standard": "erc1155"},
        {"kind": "token", "tokenId": "0", "standard": "erc721"},
    ]})
    assert sim.approvals[0].unlimited is True
    assert sim.approvals[0].amount == str(2**256-1)
    assert sim.approvals[1].approved is True
    assert sim.approvals[1].amount is None
    assert sim.approvals[2].token_id == "0"


def test_missing_evidence_remains_unknown():
    build = Build.from_json({"status": "simulated"})
    assert build.expires_at is None
    assert build.simulation is None
    sim = Simulation.from_json({"status": "passed", "approvals": [{}]})
    assert sim.approvals[0].unlimited is None
    assert sim.approvals[0].amount is None
    assert not Simulation.from_json({"status": "failed"}).passed
