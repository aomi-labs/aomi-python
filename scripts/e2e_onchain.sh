#!/usr/bin/env bash
# End-to-end: Aomi staging <- hummingbot-api (local) <- Condor.
# Never echoes keys or tokens. Layers: l1 = aomi-python, l2 = hummingbot-api, l3 = condor.
set -euo pipefail

AOMI_PY=${AOMI_PY:-$(cd "$(dirname "$0")/.." && pwd)}
HBAPI=${HBAPI:-$AOMI_PY/../hummingbot-api}
CONDOR=${CONDOR:-$AOMI_PY/../condor}
LAYERS=${LAYERS:-l1,l2,l3}

: "${AOMI_E2E_SUB:?canonical staging user uuid whose EVM wallet is server_auto}"
: "${AOMI_E2E_WALLET:?the EVM address of that user, the self-transfer target}"
: "${AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING:?staging service signing key (never printed)}"

# The service bearer is verified by the api-server, not by the portal's OAuth route, so
# point every consumer at the api-server origin.
export AOMI_URL=${AOMI_URL:-https://agent-staging-2.aomi.dev}
export AOMI_E2E_URL=$AOMI_URL

# 1. mint a 15-minute bearer; stdout is the token, keep it out of the log
AOMI_TOKEN=$(cd "$AOMI_PY" && uv run python -m aomi.auth mint --env staging --sub "$AOMI_E2E_SUB" \
  --scope "pipeline:catalog pipeline:execute custody:delegate" \
  --resource "$AOMI_URL/v1/pipeline" 2>/dev/null)
export AOMI_TOKEN
[ -n "$AOMI_TOKEN" ] || { echo "[e2e] mint failed" >&2; exit 1; }
echo "[e2e] minted staging bearer for sub ${AOMI_E2E_SUB:0:8}... (len ${#AOMI_TOKEN})"

run_l1() { (cd "$AOMI_PY" && uv run pytest -m e2e tests/e2e -q -s -p no:cacheprovider); }

start_api() {
  export HUMMINGBOT_API_URL=${HUMMINGBOT_API_URL:-http://127.0.0.1:8000}
  export API_URL=$HUMMINGBOT_API_URL
  # hummingbot-api reads USERNAME/PASSWORD; zsh pins USERNAME to the login name, so run this
  # script under bash (its shebang) or pass API_USER explicitly.
  export API_USER=${API_USER:-admin} API_PASSWORD=${API_PASSWORD:-admin}
  export HUMMINGBOT_USERNAME=$API_USER HUMMINGBOT_PASSWORD=$API_PASSWORD
  if pg_isready -h localhost -p 5432 >/dev/null 2>&1; then
    echo "[e2e] using the Postgres already listening on localhost:5432"
  else
    (cd "$HBAPI" && docker compose up postgres -d >/dev/null)
  fi
  [ -x "$HBAPI/.venv/bin/uvicorn" ] || { echo "[e2e] $HBAPI/.venv missing: see plan 'Local hummingbot-api without conda'" >&2; exit 1; }
  (
    cd "$HBAPI"
    minted_token=$AOMI_TOKEN aomi_url=$AOMI_URL
    set -a; [ -f .env ] && . ./.env; set +a
    # .env may carry an empty AOMI_TOKEN placeholder; the minted token and chosen origin win.
    AOMI_TOKEN=$minted_token AOMI_URL=$aomi_url
    # API_USER/API_PASSWORD win over whatever the shell or .env carried (zsh pins USERNAME).
    export USERNAME=$API_USER PASSWORD=$API_PASSWORD CONFIG_PASSWORD=${CONFIG_PASSWORD:-a}
    export DATABASE_URL=${DATABASE_URL:-postgresql+asyncpg://hbot:hummingbot-api@localhost:5432/hummingbot_api}
    export AOMI_URL AOMI_TOKEN
    .venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 >"$HBAPI/e2e-api.log" 2>&1 &
    echo $! >"$HBAPI/.e2e-api.pid"
  )
  trap 'kill "$(cat "$HBAPI/.e2e-api.pid" 2>/dev/null)" 2>/dev/null || true' EXIT
  for _ in $(seq 1 90); do
    curl -fsu "$API_USER:$API_PASSWORD" "$HUMMINGBOT_API_URL/accounts/" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "[e2e] hummingbot-api did not come up; see $HBAPI/e2e-api.log" >&2
  exit 1
}

run_l2() { (cd "$HBAPI" && .venv/bin/python -m pytest -m integration test/test_onchain_executor_e2e.py -q -s -p no:cacheprovider); }
run_l3() { (cd "$CONDOR" && uv run pytest -m e2e tests/e2e -q -s -p no:cacheprovider); }

[[ $LAYERS == *l1* ]] && run_l1
if [[ $LAYERS == *l2* || $LAYERS == *l3* ]]; then
  start_api
  [[ $LAYERS == *l2* ]] && run_l2
  [[ $LAYERS == *l3* ]] && run_l3
fi
echo "[e2e] done"
exit 0
