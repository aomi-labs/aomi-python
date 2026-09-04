"""Bearer helpers for service integrations.

The public ``/v1/pipeline`` verifies an EdDSA (Ed25519) JWT with claims
``sub, iss, aud, role, iat, exp, scope, resource, auth_source, principal_class``
(optionally ``client_id``, ``grant_id``, ``sid``). ``aud`` must be ``aomi-api-server``
and ``resource`` must be exactly ``<origin>/v1/pipeline``.

Minting needs ``cryptography`` (``pip install "aomi[mint]"``). Private keys are read from the
environment and never logged; the CLI prints only the token.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

API_SERVER_AUDIENCE = "aomi-api-server"
DEFAULT_SCOPE = "pipeline:catalog pipeline:execute"


@dataclass(frozen=True)
class Issuer:
    kid: str
    issuer: str
    key_env: str
    base_url: str


STAGING_ISSUER = Issuer(
    kid="aomi-bff-staging-1",
    issuer="aomi-bff",
    key_env="AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING",
    base_url="https://chat-staging.aomi.dev",
)
PROD_ISSUER = Issuer(
    kid="aomi-bff-prod-1",
    issuer="aomi-bff",
    key_env="AOMI_PORTAL_SERVICE_PRIVATE_KEY_PRODUCTION",
    base_url="https://chat.aomi.dev",
)
ISSUERS = {"staging": STAGING_ISSUER, "production": PROD_ISSUER}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_json(obj: dict[str, Any]) -> str:
    return _b64url(json.dumps(obj, separators=(",", ":"), sort_keys=False).encode())


def normalize_pem(pem: str) -> bytes:
    """Accept a PEM as stored in a shell env var: quoted, or with literal ``\\n`` sequences."""
    text = pem.strip().strip("'\"").replace("\\n", "\n").strip()
    if "BEGIN" not in text:
        raise ValueError("private key is not PEM encoded")
    return (text + "\n").encode()


def _load_private_key(pem: str):
    try:
        from cryptography.hazmat.primitives import serialization
    except ModuleNotFoundError as exc:  # pragma: no cover - import guard
        raise ImportError("minting needs the 'cryptography' package: pip install 'aomi[mint]'") from exc
    return serialization.load_pem_private_key(normalize_pem(pem), password=None)


def mint_service_bearer(
    private_key_pem: str,
    *,
    kid: str,
    issuer: str,
    sub: str,
    scope: str = DEFAULT_SCOPE,
    resource: str,
    aud: str = API_SERVER_AUDIENCE,
    auth_source: str = "oauth",
    principal_class: str = "user",
    role: str = "user",
    ttl: int = 900,
    now: int | None = None,
    client_id: str | None = None,
    grant_id: str | None = None,
    sid: str | None = None,
) -> str:
    """Sign a bearer the api-server accepts for ``/v1/pipeline``."""
    if not sub:
        raise ValueError("sub (canonical user id) is required")
    if not scope.strip():
        raise ValueError("scope must not be empty")
    if not resource.strip():
        raise ValueError("resource must not be empty")
    if principal_class not in ("user", "guest"):
        raise ValueError("principal_class must be 'user' or 'guest'")
    key = _load_private_key(private_key_pem)
    issued = int(time.time()) if now is None else int(now)
    claims: dict[str, Any] = {
        "sub": sub,
        "iss": issuer,
        "aud": aud,
        "role": role,
        "iat": issued,
        "exp": issued + int(ttl),
        "scope": " ".join(scope.split()),
        "resource": resource,
        "auth_source": auth_source,
        "principal_class": principal_class,
    }
    if client_id:
        claims["client_id"] = client_id
    if grant_id:
        claims["grant_id"] = grant_id
    if sid:
        claims["sid"] = sid
    header = {"alg": "EdDSA", "typ": "JWT", "kid": kid}
    signing_input = f"{_b64url_json(header)}.{_b64url_json(claims)}"
    signature = key.sign(signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url(signature)}"


def decode_claims(token: str) -> dict[str, Any]:
    """Read a JWT's claims without verifying it (for tests and diagnostics)."""
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


class MintingTokenProvider:
    """A ``token_provider`` that re-mints shortly before the previous token expires."""

    def __init__(
        self,
        private_key_pem: str,
        *,
        sub: str,
        resource: str,
        scope: str = DEFAULT_SCOPE,
        kid: str = STAGING_ISSUER.kid,
        issuer: str = STAGING_ISSUER.issuer,
        aud: str = API_SERVER_AUDIENCE,
        ttl: int = 900,
        refresh_ratio: float = 0.8,
        clock: Callable[[], float] = time.time,
        **claims: Any,
    ) -> None:
        self._pem = private_key_pem
        self._kwargs = dict(sub=sub, resource=resource, scope=scope, kid=kid, issuer=issuer, aud=aud, ttl=ttl, **claims)
        self._ttl = ttl
        self._refresh_after = max(1.0, ttl * refresh_ratio)
        self._clock = clock
        self._token: str | None = None
        self._minted_at = 0.0

    def __call__(self) -> str:
        now = self._clock()
        if self._token is None or now - self._minted_at >= self._refresh_after:
            self._token = mint_service_bearer(self._pem, now=int(now), **self._kwargs)
            self._minted_at = now
        return self._token


def env_token_provider(*, env: str = "AOMI_TOKEN", file_env: str = "AOMI_TOKEN_FILE") -> Callable[[], str]:
    """Return a provider that reads ``$AOMI_TOKEN_FILE`` on every call when set, else ``$AOMI_TOKEN``."""

    def _read() -> str:
        path = os.environ.get(file_env, "").strip()
        if path:
            with open(path, encoding="utf-8") as handle:
                return handle.read().strip()
        return os.environ.get(env, "").strip()

    return _read


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aomi.auth", description="Aomi bearer utilities")
    sub = parser.add_subparsers(dest="command", required=True)
    mint = sub.add_parser("mint", help="mint a service bearer for /v1/pipeline; prints only the token")
    mint.add_argument("--env", choices=sorted(ISSUERS), default="staging")
    mint.add_argument("--sub", required=True, help="canonical user id the bearer acts as")
    mint.add_argument("--scope", default=DEFAULT_SCOPE)
    mint.add_argument("--resource", default=None, help="defaults to <env base url>/v1/pipeline")
    mint.add_argument("--ttl", type=int, default=900)
    mint.add_argument("--auth-source", default="oauth")
    mint.add_argument("--principal-class", default="user", choices=["user", "guest"])
    mint.add_argument("--kid", default=None)
    mint.add_argument("--issuer", default=None)
    mint.add_argument("--key-env", default=None, help="env var holding the PEM (default per --env)")
    args = parser.parse_args(argv)

    issuer = ISSUERS[args.env]
    key_env = args.key_env or issuer.key_env
    pem = os.environ.get(key_env, "")
    if not pem:
        print(f"{key_env} is not set", file=sys.stderr)
        return 2
    token = mint_service_bearer(
        pem,
        kid=args.kid or issuer.kid,
        issuer=args.issuer or issuer.issuer,
        sub=args.sub,
        scope=args.scope,
        resource=args.resource or f"{issuer.base_url}/v1/pipeline",
        auth_source=args.auth_source,
        principal_class=args.principal_class,
        ttl=args.ttl,
    )
    sys.stdout.write(token + "\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
