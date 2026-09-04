import base64
import json

import pytest

cryptography = pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from aomi import auth  # noqa: E402


@pytest.fixture
def keypair():
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return key, pem


def _segments(token: str):
    head, payload, sig = token.split(".")

    def dec(part: str) -> bytes:
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

    return json.loads(dec(head)), json.loads(dec(payload)), dec(sig), f"{head}.{payload}"


def test_mint_service_bearer_claims_and_header(keypair):
    _, pem = keypair
    token = auth.mint_service_bearer(
        pem,
        kid="aomi-bff-staging-1",
        issuer="aomi-bff",
        sub="user-1",
        scope="pipeline:catalog  pipeline:execute",
        resource="https://chat-staging.aomi.dev/v1/pipeline",
        ttl=60,
        now=1_000,
        client_id="cli",
    )
    header, claims, _, _ = _segments(token)
    assert header == {"alg": "EdDSA", "typ": "JWT", "kid": "aomi-bff-staging-1"}
    assert claims == {
        "sub": "user-1",
        "iss": "aomi-bff",
        "aud": "aomi-api-server",
        "role": "user",
        "iat": 1_000,
        "exp": 1_060,
        "scope": "pipeline:catalog pipeline:execute",
        "resource": "https://chat-staging.aomi.dev/v1/pipeline",
        "auth_source": "oauth",
        "principal_class": "user",
        "client_id": "cli",
    }
    assert auth.decode_claims(token)["sub"] == "user-1"


def test_signature_verifies_with_public_key(keypair):
    key, pem = keypair
    token = auth.mint_service_bearer(pem, kid="k", issuer="i", sub="s", resource="r")
    _, _, sig, signing_input = _segments(token)
    key.public_key().verify(sig, signing_input.encode())


def test_pem_normalization_accepts_env_style_keys(keypair):
    _, pem = keypair
    quoted = '"' + pem.replace("\n", "\\n") + '"'
    assert auth.normalize_pem(quoted) == auth.normalize_pem(pem)
    with pytest.raises(ValueError):
        auth.normalize_pem("not a key")


def test_validation_errors(keypair):
    _, pem = keypair
    with pytest.raises(ValueError):
        auth.mint_service_bearer(pem, kid="k", issuer="i", sub="", resource="r")
    with pytest.raises(ValueError):
        auth.mint_service_bearer(pem, kid="k", issuer="i", sub="s", resource="")
    with pytest.raises(ValueError):
        auth.mint_service_bearer(pem, kid="k", issuer="i", sub="s", resource="r", scope="  ")
    with pytest.raises(ValueError):
        auth.mint_service_bearer(pem, kid="k", issuer="i", sub="s", resource="r", principal_class="admin")


def test_minting_provider_reuses_token_until_refresh_window(keypair):
    _, pem = keypair
    clock = {"t": 1_000.0}
    provider = auth.MintingTokenProvider(pem, sub="s", resource="r", ttl=100, clock=lambda: clock["t"])
    first = provider()
    clock["t"] += 50
    assert provider() == first
    clock["t"] += 31  # past 80% of ttl
    assert provider() != first
    assert auth.decode_claims(provider())["iat"] == 1_081


def test_env_token_provider_prefers_file_and_rereads_it(tmp_path, monkeypatch):
    provider = auth.env_token_provider()
    monkeypatch.setenv("AOMI_TOKEN", "env-token")
    monkeypatch.delenv("AOMI_TOKEN_FILE", raising=False)
    assert provider() == "env-token"
    path = tmp_path / "token"
    path.write_text("file-token\n")
    monkeypatch.setenv("AOMI_TOKEN_FILE", str(path))
    assert provider() == "file-token"
    path.write_text("rotated")
    assert provider() == "rotated"


def test_cli_mints_from_env_and_prints_only_the_token(keypair, monkeypatch, capsys):
    _, pem = keypair
    monkeypatch.setenv("AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING", pem)
    rc = auth._cli(["mint", "--env", "staging", "--sub", "user-9", "--scope", "pipeline:catalog"])
    out = capsys.readouterr()
    assert rc == 0 and out.err == ""
    token = out.out.strip()
    claims = auth.decode_claims(token)
    assert claims["sub"] == "user-9"
    assert claims["resource"] == "https://chat-staging.aomi.dev/v1/pipeline"
    assert claims["iss"] == "aomi-bff"
    assert pem not in out.out


def test_cli_without_key_fails_cleanly(monkeypatch, capsys):
    monkeypatch.delenv("AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING", raising=False)
    assert auth._cli(["mint", "--sub", "x"]) == 2
    assert "AOMI_PORTAL_SERVICE_PRIVATE_KEY_STAGING" in capsys.readouterr().err
