"""Live tests against Aomi staging.

Needs the staging portal signing key in ``AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING`` and the
canonical user id to act as in ``AOMI_E2E_SUB``. The self-transfer test only proves a real
transaction when that user's EVM wallet is bound as ``server_auto``; otherwise the commit
answers ``pending_approval``. This skips in optional runs and fails when
``AOMI_E2E_REQUIRE_COMMIT=1``.
"""

from __future__ import annotations

import os
import re

import pytest

from aomi import auth
from aomi.pipeline import PipelineClient, PipelineError

pytestmark = pytest.mark.e2e

KEY_ENV = auth.STAGING_ISSUER.key_env
BASE_URL = os.environ.get("AOMI_E2E_URL", auth.STAGING_ISSUER.base_url)
SUB = os.environ.get("AOMI_E2E_SUB", "")
WALLET_OVERRIDE = os.environ.get("AOMI_E2E_WALLET", "")
CHAIN_ID = int(os.environ.get("AOMI_E2E_CHAIN_ID", "8453"))
BASE_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
REQUIRE_COMMIT = os.environ.get("AOMI_E2E_REQUIRE_COMMIT", "") not in ("", "0", "false")

if not os.environ.get(KEY_ENV) or not SUB:
    message = f"set {KEY_ENV} and AOMI_E2E_SUB to run staging e2e"
    if REQUIRE_COMMIT:
        raise pytest.UsageError(message)
    pytest.skip(message, allow_module_level=True)


@pytest.fixture(scope="module")
def token_provider():
    return auth.MintingTokenProvider(
        os.environ[KEY_ENV],
        sub=SUB,
        scope="pipeline:catalog pipeline:execute custody:delegate",
        resource=f"{BASE_URL}/v1/pipeline",
        kid=auth.STAGING_ISSUER.kid,
        issuer=auth.STAGING_ISSUER.issuer,
    )


@pytest.fixture
async def client(token_provider):
    async with PipelineClient(BASE_URL, token_provider, timeout=60) as c:
        yield c


async def test_catalog_walk(client: PipelineClient):
    root = await client.root()
    assert {"evm", "svm", "apps", "skills"} <= set(root.names())
    apps = [e.name async for e in client.list_apps()]
    assert "default" in apps, apps
    ops = [e.name async for e in client.list_operations("default")]
    assert "evm_stage_tx" in ops, ops
    descriptor = await client.describe_operation("default", "evm_stage_tx")
    assert "to" in descriptor.required_args
    skills = [entry.name async for entry in client.list_skills()]
    if skills:
        assert all(skills)
        assert (await client.get_skill(skills[0])).name == skills[0]


async def test_dummy_echo_roundtrip(client: PipelineClient):
    errors: list[PipelineError] = []
    for call in (
        lambda: client.invoke("default", "dummy_echo", {"message": "hi"}),
        lambda: client.invoke_skill("dummy", "dummy_echo", {"message": "hi"}),
    ):
        try:
            res = await call()
        except PipelineError as err:
            if err.status not in (404, 422):
                raise
            errors.append(err)
            continue
        assert "hi" in str(res.result), res.raw
        return
    pytest.skip(f"dummy_echo is not exposed on this environment: {[e.code for e in errors]}")


async def test_evm_context_read_reports_the_chain(client: PipelineClient):
    ctx = await client.evm_context(CHAIN_ID)
    chains = {int(c.get("chain_id", 0)) for c in ctx.get("supported_chains", [])} if isinstance(ctx, dict) else set()
    assert CHAIN_ID in chains or int(ctx.get("chain_id", 0)) == CHAIN_ID, ctx


async def _wallet(client: PipelineClient) -> str:
    if WALLET_OVERRIDE:
        return WALLET_OVERRIDE
    holdings = await client.evm_token_holdings(CHAIN_ID, BASE_USDC)
    holder = holdings.get("holder") if isinstance(holdings, dict) else None
    assert holder, f"no wallet bound to {SUB}; set AOMI_E2E_WALLET ({holdings})"
    return str(holder)


async def test_native_self_transfer_on_base(client: PipelineClient):
    wallet = await _wallet(client)
    staged = await client.stage_evm([PipelineClient.native_transfer(wallet, chain_id=CHAIN_ID, description="e2e self-transfer")])
    assert staged.digest.startswith("sha256:")
    assert (staged.from_address or "").lower() == wallet.lower(), staged.raw
    simulated = await client.simulate(staged)
    assert simulated.is_simulated and simulated.simulation_passed, simulated.raw.get("simulation")
    try:
        outcome = await client.commit(simulated)
    except PipelineError as err:
        if err.backend_code == "pipeline_commit_failed" and not REQUIRE_COMMIT:
            pytest.skip(
                f"staging could not sign/broadcast for {wallet}: {err.backend_code} (request {err.request_id}); "
                "set AOMI_E2E_REQUIRE_COMMIT=1 to fail instead"
            )
        raise
    if outcome.awaiting_wallet and not REQUIRE_COMMIT:
        pytest.skip(f"wallet {wallet} is not server_auto on staging: commit answered {outcome.kind}")
    assert outcome.kind == "confirmed", outcome.raw
    assert len(outcome.tx_hashes) == 1 and TX_HASH_RE.match(outcome.tx_hashes[0]), outcome.raw
    print(f"\nbase tx: {outcome.tx_hashes[0]}")

    replay = await client.commit(simulated)
    assert replay.tx_hashes == outcome.tx_hashes


async def test_commit_of_a_tampered_build_is_rejected(client: PipelineClient):
    wallet = await _wallet(client)
    simulated = await client.simulate(
        await client.stage_evm([PipelineClient.native_transfer(wallet, chain_id=CHAIN_ID, description="e2e tamper probe")])
    )
    tampered = dict(simulated.raw)
    tampered["actions"] = [dict(simulated.actions[0], value="1")]
    from aomi.pipeline import Build

    with pytest.raises(PipelineError) as exc:
        await client.commit(Build.from_json(tampered), idempotency_key="idem_tamper_probe")
    assert exc.value.status in (409, 422), exc.value
