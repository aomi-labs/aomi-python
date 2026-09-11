import copy

import pytest

from aomi.pipeline import Build, CommitOutcome, PipelineClient
from tests.conftest import (
    COMMIT_AA,
    COMMIT_PENDING,
    DIGEST,
    SIMULATED_BUILD,
    STAGED_BUILD,
    TX_HASH,
    WALLET,
)


async def test_stage_simulate_commit_happy_path(client: PipelineClient, fake):
    staged = await client.stage_evm([PipelineClient.native_transfer(WALLET, chain_id=8453)])
    assert staged.status == "staged" and not staged.is_simulated
    assert staged.digest == DIGEST
    assert staged.from_address == WALLET
    assert staged.chain_ids == {8453}
    assert staged.simulation is None

    simulated = await client.simulate(staged)
    assert simulated.is_simulated
    assert simulated.simulation is not None and simulated.simulation.passed
    assert simulated.simulation.gas is not None and simulated.simulation.gas.native_cost == "21000000000"
    assert simulated.simulation.balance_changes[0].symbol == "ETH"
    assert simulated.summary == SIMULATED_BUILD["summary"]

    outcome = await client.commit(simulated)
    assert outcome.kind == "confirmed" and outcome.confirmed
    assert outcome.tx_hashes == [TX_HASH]
    assert outcome.digest == DIGEST

    stage_call = fake.calls("POST", "/v1/pipeline/evm/stage")[0]
    assert stage_call["json"] == {"actions": [PipelineClient.native_transfer(WALLET, chain_id=8453)]}
    simulate_call = fake.calls("POST", "/v1/pipeline/evm/simulate")[0]
    assert simulate_call["json"] == {"build": STAGED_BUILD}
    commit_call = fake.calls("POST", "/v1/pipeline/evm/commit")[0]
    assert commit_call["json"] == {"build": SIMULATED_BUILD}


async def test_stage_passes_app_and_skills(client, fake):
    await client.stage_evm([PipelineClient.native_transfer(WALLET, chain_id=1)], app="default", skills=["aave"])
    assert fake.calls("POST", "/v1/pipeline/evm/stage")[0]["json"]["app"] == "default"
    assert fake.calls("POST", "/v1/pipeline/evm/stage")[0]["json"]["skills"] == ["aave"]


async def test_stage_refuses_empty_actions(client):
    with pytest.raises(ValueError):
        await client.stage_evm([])


async def test_commit_uses_digest_as_default_idempotency_key(client, fake):
    build = await client.simulate(await client.stage_evm([PipelineClient.native_transfer(WALLET, chain_id=8453)]))
    await client.commit(build)
    assert fake.calls("POST", "/v1/pipeline/evm/commit")[0]["headers"]["idempotency-key"] == DIGEST


async def test_commit_honours_explicit_idempotency_key(client, fake):
    build = Build.from_json(copy.deepcopy(SIMULATED_BUILD))
    await client.commit(build, idempotency_key="checkout-42")
    assert fake.calls("POST", "/v1/pipeline/evm/commit")[0]["headers"]["idempotency-key"] == "checkout-42"


async def test_commit_refuses_a_staged_build_locally(client, fake):
    with pytest.raises(ValueError):
        await client.commit(Build.from_json(copy.deepcopy(STAGED_BUILD)))
    assert fake.calls("POST", "/v1/pipeline/evm/commit") == []


async def test_every_post_carries_an_idempotency_key_and_request_id(client, fake):
    await client.stage_evm([PipelineClient.native_transfer(WALLET, chain_id=8453)])
    await client.invoke("default", "dummy_echo", {"message": "hi"})
    await client.read("evm", "context", {})
    for call in fake.calls("POST"):
        assert call["headers"]["idempotency-key"].startswith("idem_")
        assert len(call["headers"]["x-request-id"]) == 32


async def test_build_from_operation_returns_simulated_build(client, fake):
    build = await client.build("evm", app="default", operation="evm_stage_tx", arguments={"to": WALLET})
    assert build.is_simulated
    body = fake.calls("POST", "/v1/pipeline/evm/build")[0]["json"]
    assert body == {"app": "default", "operation": "evm_stage_tx", "arguments": {"to": WALLET}}


async def test_build_validation_rejects_operation_and_operations_together(client):
    with pytest.raises(ValueError):
        await client.build("evm", operation="x", operations=[{"operation": "y", "arguments": {}}])
    with pytest.raises(ValueError):
        await client.build("evm")
    with pytest.raises(ValueError):
        await client.build("evm", arguments={"a": 1}, operations=[{"operation": "y", "arguments": {}}])


async def test_stage_svm_bodies(client, fake):
    await client.stage_svm(instructions=[{"programId": "p", "accounts": [], "data": "AA=="}])
    await client.stage_svm(transaction={"transaction": "AA=="})
    calls = fake.calls("POST", "/v1/pipeline/svm/stage")
    assert calls[0]["json"]["kind"] == "instructions"
    assert calls[1]["json"] == {"kind": "transaction", "transaction": {"transaction": "AA=="}}
    with pytest.raises(ValueError):
        await client.stage_svm()


async def test_invoke_returns_result_and_build(client):
    res = await client.invoke("default", "evm_stage_tx", {"to": WALLET})
    assert res.evm_build is not None and res.evm_build.is_simulated
    echo = await client.invoke_skill("dummy", "dummy_echo", {"message": "hi"})
    assert echo.result == {"echo": "hi"} and echo.build is None


async def test_read_alias_unwraps_result_envelope(client, fake):
    ctx = await client.evm_context(8453)
    assert ctx == {"chain_id": 8453, "block_number": 1}
    assert fake.calls("POST", "/v1/pipeline/evm/context")[0]["json"] == {"chain_id": 8453}
    acct = await client.evm_account(WALLET, 8453)
    assert acct["address"] == WALLET
    holdings = await client.evm_token_holdings(8453, "0xusdc")
    assert holdings["holder"] == WALLET
    assert fake.calls("POST", "/v1/pipeline/evm/token-holdings")[0]["json"] == {"chain_id": 8453, "token_address": "0xusdc"}


async def test_native_transfer_helper_shape():
    call = PipelineClient.native_transfer(WALLET, chain_id=8453)
    assert call == {
        "to": WALLET,
        "description": "native transfer",
        "data": {"signature": "", "args": [], "raw": ""},
        "chain_id": 8453,
        "value": "0",
    }
    contract = PipelineClient.contract_call(
        WALLET, chain_id=1, signature="approve(address,uint256)", args=["0x1", 5], description="approve", protocol="aave"
    )
    assert contract["data"] == {"signature": "approve(address,uint256)", "args": ["0x1", "5"], "raw": ""}
    assert contract["protocol"] == "aave"


async def test_run_evm_convenience(client):
    build, outcome = await client.run_evm([PipelineClient.native_transfer(WALLET, chain_id=8453)])
    assert build.is_simulated and outcome is not None and outcome.confirmed
    build, outcome = await client.run_evm([PipelineClient.native_transfer(WALLET, chain_id=8453)], commit=False)
    assert outcome is None


def test_commit_outcome_pending_approval():
    outcome = CommitOutcome.from_response(COMMIT_PENDING)
    assert outcome.kind == "pending_approval" and outcome.awaiting_wallet
    assert outcome.tx_ids == [1] and outcome.tx_hashes == []
    assert outcome.requests[0]["kind"] == "wallet_tx_request"


def test_commit_outcome_aa_sign_request():
    outcome = CommitOutcome.from_response(COMMIT_AA)
    assert outcome.kind == "aa_sign_request" and outcome.awaiting_wallet and not outcome.confirmed


def test_commit_outcome_unknown_status():
    outcome = CommitOutcome.from_response({"status": "committed", "digest": DIGEST, "result": {"foo": 1}, "requests": []})
    assert outcome.kind == "unknown" and not outcome.confirmed


def test_commit_outcome_nested_result_is_unwrapped():
    body = {"status": "committed", "digest": DIGEST, "result": {"result": {"status": "confirmed", "tx_hashes": ["0x1"]}}}
    assert CommitOutcome.from_response(body).tx_hashes == ["0x1"]


def test_svm_commit_outcome_reads_results_list():
    body = {
        "status": "committed",
        "digest": DIGEST,
        "results": [{"status": "confirmed", "signature": "5ig"}, {"status": "confirmed", "tx_hashes": ["6ig"]}],
        "requests": [],
    }
    outcome = CommitOutcome.from_response(body)
    assert outcome.kind == "confirmed" and outcome.tx_hashes == ["5ig", "6ig"]


async def test_token_provider_str_callable_and_coroutine(server, fake):
    base = str(server.make_url("")).rstrip("/")
    calls = []

    def sync_provider():
        calls.append("sync")
        return "Bearer sync-token"

    async def async_provider():
        calls.append("async")
        return "async-token"

    async with PipelineClient(base, sync_provider) as c:
        await c.root()
    async with PipelineClient(base, async_provider) as c:
        await c.root()
    tokens = [r["headers"]["authorization"] for r in fake.requests]
    assert tokens == ["Bearer sync-token", "Bearer async-token"]
    assert calls == ["sync", "async"]


async def test_token_provider_is_called_per_request(server, fake):
    seq = iter(["t1", "t2"])
    async with PipelineClient(str(server.make_url("")).rstrip("/"), lambda: next(seq)) as c:
        await c.root()
        await c.root()
    assert [r["headers"]["authorization"] for r in fake.requests] == ["Bearer t1", "Bearer t2"]


def test_svm_build_exposes_the_payer_and_flat_action_summaries():
    raw = {
        "version": 1,
        "status": "simulated",
        "actions": [
            {
                "lane": "instruction",
                "id": 1,
                "instruction": {
                    "payer": "B3M1JwTUNYUHhmKAKgxdzupqJwz5RsgGWUypVu2ebpQG",
                    "cluster": "mainnet-beta",
                    "program_id": "ComputeBudget111111111111111111111111111111",
                    "accounts": [],
                    "data_base64": "AsBcFQA=",
                    "description": "Jupiter swap 0.001 SOL to USDC",
                    "kind": "jupiter_swap",
                    "pending_ix_id": 1,
                },
            }
        ],
        "provenance": {"app": "default", "skills": ["jupiter"], "operations": []},
        "digest": DIGEST,
    }
    build = Build.from_json(raw, "svm")
    assert build.from_address == "B3M1JwTUNYUHhmKAKgxdzupqJwz5RsgGWUypVu2ebpQG"
    summary = build.action_summaries[0]
    assert summary["lane"] == "instruction" and summary["program_id"].startswith("ComputeBudget")
    assert summary["kind"] == "jupiter_swap" and summary["pending_id"] == 1
    evm = Build.from_json(copy.deepcopy(SIMULATED_BUILD))
    assert evm.action_summaries[0]["to"] == WALLET and evm.action_summaries[0]["pending_id"] == 1


async def test_invoke_hosted_identity_is_query_bound_and_preserves_arguments(client, fake):
    await client.invoke("default", "dummy_echo", {"application_id": "argument"},
                        application_id=42, platform="partner")
    call = fake.requests[-1]
    assert call["query"] == {"application_id": "42", "platform": "partner"}
    assert call["json"] == {"application_id": "argument"}


@pytest.mark.parametrize("application_id", [True, False, 0, -1, 1.5, "42", 2**63])
async def test_invoke_rejects_invalid_identity_before_network(client, fake, application_id):
    before = len(fake.requests)
    with pytest.raises(ValueError, match="application_id"):
        await client.invoke("default", "dummy_echo", application_id=application_id)
    assert len(fake.requests) == before
