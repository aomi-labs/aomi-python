# aomi

Python client for the [Aomi Pipeline API](https://aomi.dev/docs/integrate/pipeline): discover the
live catalog of Apps and skills, read chain state, and walk a transaction through
stage → simulate → commit with fork simulation in between.

```python
from aomi.pipeline import PipelineClient

async with PipelineClient(PipelineClient.STAGING, token) as aomi:
    build = await aomi.stage_evm([PipelineClient.native_transfer(addr, chain_id=8453)])
    build = await aomi.simulate(build)
    outcome = await aomi.commit(build)          # Idempotency-Key defaults to build.digest
    print(outcome.kind, outcome.tx_hashes)      # "confirmed", ["0x…"]
```

The Build returned by the API is kept verbatim and posted back unchanged, because the
Pipeline v2 binds `actions`, `origin`, and `expiresAt` to the digest and server
attestation; the typed wrappers only read.

## Install

```bash
pip install "aomi @ git+https://github.com/aomi-labs/aomi-python@v0.1.3"
pip install "aomi[mint] @ git+https://github.com/aomi-labs/aomi-python@v0.1.3"
```

## Auth

Send an OAuth or service bearer. `aomi.auth` can mint a service bearer from an Ed25519 key:

```bash
export AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING="-----BEGIN PRIVATE KEY----- …"
python -m aomi.auth mint --env staging --sub <user-uuid> \
  --scope "pipeline:catalog pipeline:execute" \
  --resource https://chat-staging.aomi.dev/v1/pipeline
```

Scopes: `pipeline:catalog` for every GET, `pipeline:execute` for every POST, and
`custody:delegate` when the commit should be signed server-side by a `server_auto` wallet.

## Hosted app operations

Pass the registered numeric application identity when invoking a hosted app. The
server checks the app name and optional platform hint against that identity and
uses it for funding admission; operation arguments remain separate.

```python
result = await aomi.invoke(
    "solana-defi", "solana_defi_venues", {},
    application_id=registered_application_id,
)
```

## Exact lending plans

`LendingPlan` constructs Aave V3 supply (bounded approval then supply) and withdrawal
calls. Select the trusted deployment, asset and signing wallet yourself. Amounts are
positive integers in raw token units; USDC uses six decimals.

```python
from aomi.pipeline import LendingPlan

plan = LendingPlan(chain_id=chain_id, pool=pool, asset=usdc, wallet=wallet,
                   amount=100_000_000, action="supply")
build = await aomi.stage_evm(plan.calls())
build = await aomi.simulate(build)
plan.verify(build)  # exact wallet, chain, targets, amounts and calldata
# Review build.simulation.balance_changes, approvals, gas and warnings here.
# Only commit after your own authorization, budget and simulation checks.
```

Verification rejects changed recipients, unlimited approvals and extra calls. It
does not establish protocol trust, market valuation, aggregate exposure or a final
gas fee ceiling. Simulation evidence includes approval authority and exact raw token
amounts; neither a successful simulation nor a deposit receipt is realized profit.

## Tests

```bash
uv sync && uv run pytest -q                 # fake-server unit tests
AOMI_E2E_SUB=<uuid> uv run pytest -m e2e    # live staging (needs the staging key in env)
```
