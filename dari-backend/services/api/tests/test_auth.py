from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
import jwt
import pytest

from app import auth as auth_module
from app.auth import SupabaseJwtVerifier, VerifiedSupabaseUser, _fetch_issuer
from app.dependencies import require_bearer_token
from app.settings import Settings
from tests.helpers import build_test_app, build_test_client


def test_route_dependency_rejects_non_bearer_auth_scheme() -> None:
    app = build_test_app()
    router = APIRouter()

    @router.get("/protected")
    async def protected(token: str = Depends(require_bearer_token)) -> dict[str, str]:
        return {"token": token}

    app.include_router(router)

    with TestClient(app) as client:
        response = client.get("/protected", headers={"Authorization": "Basic abc"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid API key"


def test_route_dependency_accepts_bearer_auth_scheme() -> None:
    app = build_test_app()
    router = APIRouter()

    @router.get("/protected")
    async def protected(token: str = Depends(require_bearer_token)) -> dict[str, str]:
        return {"token": token}

    app.include_router(router)

    with TestClient(app) as client:
        response = client.get("/protected", headers={"Authorization": "Bearer abc"})

    assert response.status_code == 200
    assert response.json() == {"token": "abc"}


def test_auth_config_includes_web_cli_magic_link_config() -> None:
    with build_test_client(web_app_url="https://app.dari.test") as client:
        response = client.get("/v1/auth/config")

    assert response.status_code == 200
    assert response.json()["providers"] == ["google", "email"]
    assert response.json()["web_app_url"] == "https://app.dari.test"


def test_supabase_jwt_verifier_requires_supabase_config() -> None:
    with pytest.raises(RuntimeError, match="Supabase auth is not configured"):
        SupabaseJwtVerifier(
            Settings(
                credentials_cipher_backend="insecure",
                object_store_backend="memory",
            )
        )


def test_supabase_jwt_verifier_decodes_and_caches_issuer(monkeypatch) -> None:
    calls: dict[str, object] = {"fetches": 0}

    class FakeSigningKey:
        key = "public-key"

    class FakeJwksClient:
        def __init__(self, url: str) -> None:
            calls["jwks_url"] = url

        def get_signing_key_from_jwt(self, token: str) -> FakeSigningKey:
            calls["token"] = token
            return FakeSigningKey()

    def fake_fetch_issuer(discovery_url: str) -> str:
        calls["fetches"] = int(calls["fetches"]) + 1
        calls["discovery_url"] = discovery_url
        return "https://issuer.example"

    def fake_decode(*args: object, **kwargs: object) -> dict[str, object]:
        calls["decode_args"] = args
        calls["decode_kwargs"] = kwargs
        return {
            "sub": "sup_123",
            "email": "user@example.test",
            "user_metadata": {"full_name": " User Name "},
        }

    monkeypatch.setattr(auth_module, "PyJWKClient", FakeJwksClient)
    monkeypatch.setattr(auth_module, "_fetch_issuer", fake_fetch_issuer)
    monkeypatch.setattr(auth_module.jwt, "decode", fake_decode)

    verifier = SupabaseJwtVerifier(
        Settings(
            credentials_cipher_backend="insecure",
            object_store_backend="memory",
            supabase_url="https://supabase.example/",
            supabase_publishable_key="pk_test",
        )
    )

    assert verifier.verify_access_token("jwt-token") == VerifiedSupabaseUser(
        subject="sup_123",
        email="user@example.test",
        display_name="User Name",
    )
    assert verifier.verify_access_token("jwt-token").display_name == "User Name"
    assert calls["fetches"] == 1
    assert calls["jwks_url"] == (
        "https://supabase.example/auth/v1/.well-known/jwks.json"
    )
    assert calls["discovery_url"] == (
        "https://supabase.example/auth/v1/.well-known/openid-configuration"
    )
    assert calls["decode_kwargs"] == {
        "algorithms": ["RS256", "ES256", "EdDSA"],
        "issuer": "https://issuer.example",
        "options": {"verify_aud": False},
    }


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"email": "user@example.test"}, "missing `sub`"),
        ({"sub": "sup_123"}, "neither `email` nor `phone`"),
        ({"sub": "sup_123", "email": "", "phone": ""}, "neither `email` nor `phone`"),
        (
            {"sub": "sup_123", "email": "user@example.test", "user_metadata": {}},
            "",
        ),
        (
            {
                "sub": "sup_123",
                "email": "user@example.test",
                "user_metadata": {"name": "Fallback Name"},
            },
            "",
        ),
    ],
)
def test_supabase_jwt_verifier_validates_claims(
    monkeypatch,
    payload: dict[str, object],
    match: str,
) -> None:
    class FakeSigningKey:
        key = "public-key"

    class FakeJwksClient:
        def __init__(self, url: str) -> None:
            pass

        def get_signing_key_from_jwt(self, token: str) -> FakeSigningKey:
            return FakeSigningKey()

    monkeypatch.setattr(auth_module, "PyJWKClient", FakeJwksClient)
    monkeypatch.setattr(auth_module, "_fetch_issuer", lambda discovery_url: "issuer")
    monkeypatch.setattr(auth_module.jwt, "decode", lambda *args, **kwargs: payload)

    verifier = SupabaseJwtVerifier(
        Settings(
            credentials_cipher_backend="insecure",
            object_store_backend="memory",
            supabase_url="https://supabase.example",
            supabase_publishable_key="pk_test",
        )
    )

    if match:
        with pytest.raises(jwt.InvalidTokenError, match=match):
            verifier.verify_access_token("jwt-token")
    else:
        user = verifier.verify_access_token("jwt-token")
        assert user.subject == "sup_123"
        assert user.email == "user@example.test"


def test_fetch_issuer_reads_oidc_discovery(monkeypatch) -> None:
    calls: dict[str, object] = {}

    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> str:
            return '{"issuer": "https://issuer.example"}'

    def fake_urlopen(url: str, *, timeout: int) -> FakeResponse:
        calls["url"] = url
        calls["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(auth_module, "urlopen", fake_urlopen)

    assert _fetch_issuer("https://supabase.example/.well-known") == (
        "https://issuer.example"
    )
    assert calls == {
        "url": "https://supabase.example/.well-known",
        "timeout": 10,
    }


def test_fetch_issuer_rejects_missing_issuer(monkeypatch) -> None:
    class FakeResponse:
        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> str:
            return "{}"

    monkeypatch.setattr(auth_module, "urlopen", lambda *args, **kwargs: FakeResponse())

    with pytest.raises(RuntimeError, match="returned no issuer"):
        _fetch_issuer("https://supabase.example/.well-known")


def test_supabase_jwt_verifier_rejects_emails_outside_allowlist(monkeypatch) -> None:
    class FakeSigningKey:
        key = "public-key"

    class FakeJwksClient:
        def __init__(self, url: str) -> None:
            pass

        def get_signing_key_from_jwt(self, token: str) -> FakeSigningKey:
            return FakeSigningKey()

    payloads = {
        "insider": {"sub": "sup_1", "email": "Avyay@Mupt.ai"},
        "outsider": {"sub": "sup_2", "email": "someone@example.test"},
        "phone": {"sub": "sup_3", "email": "", "phone": "15551234567"},
    }
    monkeypatch.setattr(auth_module, "PyJWKClient", FakeJwksClient)
    monkeypatch.setattr(auth_module, "_fetch_issuer", lambda discovery_url: "issuer")
    monkeypatch.setattr(
        auth_module.jwt, "decode", lambda token, *args, **kwargs: payloads[token]
    )

    verifier = SupabaseJwtVerifier(
        Settings(
            credentials_cipher_backend="insecure",
            object_store_backend="memory",
            supabase_url="https://supabase.example",
            supabase_publishable_key="pk_test",
            allowed_user_emails="avyay@mupt.ai, ben@mupt.ai",
        )
    )

    assert verifier.verify_access_token("insider").subject == "sup_1"
    with pytest.raises(jwt.InvalidTokenError, match="restricted"):
        verifier.verify_access_token("outsider")
    with pytest.raises(jwt.InvalidTokenError, match="restricted"):
        verifier.verify_access_token("phone")


def test_supabase_jwt_verifier_accepts_phone_only_users(monkeypatch) -> None:
    class FakeSigningKey:
        key = "public-key"

    class FakeJwksClient:
        def __init__(self, url: str) -> None:
            pass

        def get_signing_key_from_jwt(self, token: str) -> FakeSigningKey:
            return FakeSigningKey()

    monkeypatch.setattr(auth_module, "PyJWKClient", FakeJwksClient)
    monkeypatch.setattr(auth_module, "_fetch_issuer", lambda discovery_url: "issuer")
    monkeypatch.setattr(
        auth_module.jwt,
        "decode",
        lambda *args, **kwargs: {"sub": "sup_3", "email": "", "phone": "15551234567"},
    )
    verifier = SupabaseJwtVerifier(
        Settings(
            credentials_cipher_backend="insecure",
            object_store_backend="memory",
            supabase_url="https://supabase.example",
            supabase_publishable_key="pk_test",
        )
    )

    user = verifier.verify_access_token("jwt-token")
    assert (user.email, user.phone) == (None, "+15551234567")
