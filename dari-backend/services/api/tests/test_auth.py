import asyncio
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from agent_host.db import Organization, OrganizationCreditGrant, User
from app import auth as auth_module
from app.auth import SupabaseJwtVerifier, VerifiedSupabaseUser, _fetch_issuer
from app.dependencies import require_bearer_token
from app.settings import Settings
from tests.helpers import build_test_app, build_test_client, install_test_supabase_user


def test_require_bearer_token_rejects_missing_token() -> None:
    with pytest.raises(HTTPException) as exc_info:
        require_bearer_token(None)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Missing or invalid API key"


def test_require_bearer_token_returns_token_when_present() -> None:
    assert require_bearer_token("test_api_key") == "test_api_key"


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


def test_auth_userinfo_returns_identity_without_platform_bootstrap() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.userinfo.payload",
            subject="sup_userinfo_123",
            email="userinfo@example.test",
            display_name="User Info",
        )

        response = client.get(
            "/v1/auth/userinfo",
            headers={"Authorization": f"Bearer {user_token}"},
        )

        async def count_platform_rows() -> tuple[int, int, int]:
            async with client.app.state.db_session_factory() as session:
                users = await session.scalar(select(func.count()).select_from(User))
                organizations = await session.scalar(
                    select(func.count()).select_from(Organization),
                )
                credit_grants = await session.scalar(
                    select(func.count()).select_from(OrganizationCreditGrant),
                )
                return users or 0, organizations or 0, credit_grants or 0

        platform_rows = asyncio.run(count_platform_rows())

    assert response.status_code == 200
    assert response.json() == {
        "auth_subject": "sup_userinfo_123",
        "email": "userinfo@example.test",
        "display_name": "User Info",
    }
    assert platform_rows == (0, 0, 0)


def test_auth_userinfo_rejects_invalid_session() -> None:
    with build_test_client() as client:
        install_test_supabase_user(client.app, token="known-token")
        response = client.get(
            "/v1/auth/userinfo",
            headers={"Authorization": "Bearer unknown-token"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid user session"


def test_supabase_jwt_verifier_requires_supabase_config() -> None:
    with pytest.raises(RuntimeError, match="Supabase auth is not configured"):
        SupabaseJwtVerifier(
            Settings(
                credentials_cipher_backend="insecure",
                source_snapshot_store_backend="memory",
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
            "amr": [{"method": "oauth", "timestamp": 1}],
        }

    monkeypatch.setattr(auth_module, "PyJWKClient", FakeJwksClient)
    monkeypatch.setattr(auth_module, "_fetch_issuer", fake_fetch_issuer)
    monkeypatch.setattr(auth_module.jwt, "decode", fake_decode)

    verifier = SupabaseJwtVerifier(
        Settings(
            credentials_cipher_backend="insecure",
            source_snapshot_store_backend="memory",
            supabase_url="https://supabase.example/",
            supabase_publishable_key="pk_test",
        )
    )

    assert verifier.verify_access_token("jwt-token") == VerifiedSupabaseUser(
        subject="sup_123",
        email="user@example.test",
        display_name="User Name",
        email_verified=True,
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
        ({"sub": "sup_123"}, "missing `email`"),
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
        (
            {
                "sub": "sup_123",
                "email": "user@example.test",
                "user_metadata": {"email_verified": "true"},
            },
            "",
        ),
        # user_metadata is client-writable, so a spoofed email_verified claim
        # must never count as verification without a trusted AMR method.
        (
            {
                "sub": "sup_123",
                "email": "user@example.test",
                "user_metadata": {"email_verified": True},
                "amr": [{"method": "password", "timestamp": 1}],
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
            source_snapshot_store_backend="memory",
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
        assert user.email_verified is False


@pytest.mark.parametrize(
    ("amr", "expected"),
    [
        ([{"method": "oauth", "timestamp": 1}], True),
        ([{"method": "otp", "timestamp": 1}], True),
        ([{"method": "magiclink", "timestamp": 1}], True),
        ([{"method": "password", "timestamp": 1}], False),
        ([{"method": "password"}, {"method": "otp"}], True),
        ([], False),
        (None, False),
        ("oauth", False),
        ([{"no_method": "oauth"}, "oauth"], False),
    ],
)
def test_email_verified_from_amr(amr: object, expected: bool) -> None:
    assert auth_module._email_verified_from_amr(amr) is expected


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
