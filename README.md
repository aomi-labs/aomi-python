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
`digest` seals `actions` and `provenance`; the typed wrappers only read.

## Install

```bash
pip install "aomi @ git+https://github.com/aomi-labs/aomi-python"
pip install "aomi[mint] @ ..."     # adds Ed25519 bearer minting for service integrations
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

## Tests

```bash
uv sync && uv run pytest -q                 # fake-server unit tests
AOMI_E2E_SUB=<uuid> uv run pytest -m e2e    # live staging (needs the staging key in env)
```
