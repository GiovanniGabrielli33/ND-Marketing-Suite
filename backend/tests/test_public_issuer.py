"""
Public demo (ngrok): tokens issued through the public domain carry that issuer.
They must be accepted alongside the local one — and nothing else.
"""
from __future__ import annotations

import base64
import time
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt

PUBLIC = "https://resurrect-exert-trace.ngrok-free.dev"


def _b64(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture(scope="module")
def keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    pub = key.public_key().public_numbers()
    jwks = {"keys": [{"kty": "RSA", "kid": "k1", "use": "sig", "n": _b64(pub.n), "e": _b64(pub.e)}]}
    return pem, jwks


def _token(pem, iss, **claims):
    now = int(time.time())
    payload = {"sub": "u-max", "iss": iss, "iat": now, "exp": now + 300,
               "typ": "Bearer", "azp": "nd-frontend", **claims}
    return jwt.encode(payload, pem, algorithm="RS256", headers={"kid": "k1"})


def test_issuers_list(app):
    from app.config import settings
    with (
        patch.object(settings, "keycloak_url", "http://localhost:8080"),
        patch.object(settings, "keycloak_public_urls", f" {PUBLIC}/ , ,{PUBLIC}"),
    ):
        assert settings.keycloak_issuers == [
            "http://localhost:8080/realms/nd-marketing",
            f"{PUBLIC}/realms/nd-marketing",
        ]
    with patch.object(settings, "keycloak_public_urls", ""):
        assert settings.keycloak_issuers == [settings.keycloak_issuer]


@pytest.mark.asyncio
@pytest.mark.parametrize("iss,ok", [
    ("http://localhost:8080/realms/nd-marketing", True),
    (f"{PUBLIC}/realms/nd-marketing", True),
    (f"{PUBLIC}/realms/master", False),
    ("https://evil.example/realms/nd-marketing", False),
])
async def test_verify_token_accepts_local_and_public_issuer(app, keypair, iss, ok):
    from app.config import settings
    from app.dependencies import auth
    pem, jwks = keypair
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=_token(pem, iss))
    with (
        patch.object(settings, "keycloak_url", "http://localhost:8080"),
        patch.object(settings, "keycloak_realm", "nd-marketing"),
        patch.object(settings, "keycloak_public_urls", PUBLIC),
        patch.object(auth, "_get_jwks", AsyncMock(return_value=jwks)),
    ):
        if ok:
            user = await auth.verify_token(creds)
            assert user.sub == "u-max"
        else:
            with pytest.raises(HTTPException) as exc:
                await auth.verify_token(creds)
            assert exc.value.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("claims,ok", [
    ({}, True),
    ({"azp": "admin-cli"}, False),           # token of another client of the realm
    ({"azp": None}, False),
    ({"typ": "ID"}, False),                  # ID token of our own client
    ({"typ": "Refresh"}, False),
], ids=["access-token", "other-client", "no-azp", "id-token", "refresh-token"])
async def test_only_access_tokens_of_the_frontend_client(app, keypair, claims, ok):
    from app.config import settings
    from app.dependencies import auth
    pem, jwks = keypair
    token = _token(pem, "http://localhost:8080/realms/nd-marketing", **claims)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with (
        patch.object(settings, "keycloak_url", "http://localhost:8080"),
        patch.object(settings, "keycloak_realm", "nd-marketing"),
        patch.object(auth, "_get_jwks", AsyncMock(return_value=jwks)),
    ):
        if ok:
            assert (await auth.verify_token(creds)).sub == "u-max"
        else:
            with pytest.raises(HTTPException) as exc:
                await auth.verify_token(creds)
            assert exc.value.status_code == 401
