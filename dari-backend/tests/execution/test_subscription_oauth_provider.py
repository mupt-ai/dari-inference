from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

from agent_host.application import (
    SubscriptionOAuthClient as SubscriptionOAuthClientProtocol,
)
from agent_host.contracts import (
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.execution import (
    SubscriptionOAuthClient,
    SubscriptionOAuthProviderError,
)
from agent_host.execution.oauth_connections import (
    AnthropicClaudeCodeOAuthConnection,
    GitHubCopilotOAuthConnection,
    MetaMuseOAuthConnection,
    OpenAIOAuthConnection,
    OpenCodeGoConnection,
    VercelTokenPassConnection,
    XaiGrokOAuthConnection,
    anthropic,
    authorization,
    encoding,
    github,
    http,
    meta,
    opencode,
    openai,
    tokens,
    vercel,
    xai,
)


def openai_access_token(
    account_id: str | None = "acct_123",
    *,
    email: str | None = None,
    plan: dict[str, object] | None = None,
) -> str:
    header = encoding.url_safe_base64(b'{"alg":"none"}')
    claims: dict[str, object] = {
        "exp": int((datetime.now(tz=UTC) + timedelta(hours=1)).timestamp())
    }
    if email is not None:
        claims["email"] = email
    if account_id is not None:
        claims["https://api.openai.com/auth"] = {
            "chatgpt_account_id": account_id,
            **(plan or {}),
        }
    payload = encoding.url_safe_base64(json.dumps(claims).encode())
    return f"{header}.{payload}.signature"


def openai_client() -> SubscriptionOAuthClientProtocol:
    return SubscriptionOAuthClient((OpenAIOAuthConnection(),))


def anthropic_client() -> SubscriptionOAuthClientProtocol:
    return SubscriptionOAuthClient((AnthropicClaudeCodeOAuthConnection(),))


def meta_client() -> SubscriptionOAuthClientProtocol:
    return SubscriptionOAuthClient((MetaMuseOAuthConnection(),))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("organization", "expected_plan"),
    [
        ({"organization_type": "claude_max"}, "Max"),
        ({"organization_type": "claude_pro"}, "Pro"),
        ({"organization_type": "claude_team"}, "Team"),
        ({"organization_type": "claude_enterprise"}, "Enterprise"),
        ({"organization_type": "unknown"}, None),
        ({"organization_type": []}, None),
        (None, None),
        ("unavailable", None),
    ],
)
async def test_anthropic_pkce_flow_accepts_pasted_code(
    monkeypatch, organization, expected_plan
) -> None:
    posted: list[dict[str, object]] = []

    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        assert url == anthropic.TOKEN_URL
        assert operation == "Anthropic subscription token exchange"
        posted.append(payload)
        return {
            "access_token": "sk-ant-oat-access",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "account": {"uuid": "acct-uuid", "email_address": "max@example.test"},
        }

    def profile_response(request, timeout):
        assert request.full_url == "https://api.anthropic.com/api/oauth/profile"
        assert request.get_method() == "GET"
        assert request.data is None
        assert request.get_header("Anthropic-beta") == "oauth-2025-04-20"
        assert request.get_header("Authorization") == "Bearer sk-ant-oat-access"
        if organization == "unavailable":
            raise URLError("profile temporarily unavailable")
        return FakeResponse(json.dumps({"organization": organization}).encode())

    monkeypatch.setattr(http, "urlopen", profile_response)
    monkeypatch.setattr(anthropic, "post_json", fake_post_json)
    client = anthropic_client()

    started = await client.start(SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE)
    query = parse_qs(urlparse(started.authorization_url).query)
    state = started.flow_payload["state"]
    completed = await client.complete(
        SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
        flow_payload=started.flow_payload,
        authorization_response=f"anthropic-code#{state}",
    )

    assert started.authorization_url.startswith(anthropic.AUTHORIZE_URL)
    assert query["client_id"] == [anthropic.CLIENT_ID]
    assert query["redirect_uri"] == [anthropic.REDIRECT_URI]
    assert query["scope"] == [anthropic.CLAUDE_CODE_SCOPES]
    assert query["state"] == [state]
    assert state != started.flow_payload["code_verifier"]
    assert query["code_challenge_method"] == ["S256"]
    assert completed.provider is SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    assert completed.access_token == "sk-ant-oat-access"
    assert completed.account_email == "max@example.test"
    assert completed.safe_metadata().get("plan") == expected_plan
    assert posted == [
        {
            "grant_type": "authorization_code",
            "client_id": anthropic.CLIENT_ID,
            "code": "anthropic-code",
            "state": state,
            "redirect_uri": anthropic.REDIRECT_URI,
            "code_verifier": started.flow_payload["code_verifier"],
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("profile_failure", [False, True])
async def test_anthropic_refresh_retains_omitted_refresh_token(
    monkeypatch, profile_failure
) -> None:
    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        assert url == anthropic.TOKEN_URL
        assert payload["refresh_token"] == "old-refresh"
        assert payload["scope"] == anthropic.CLAUDE_CODE_SCOPES
        assert operation == "Anthropic subscription token refresh"
        return {"access_token": "sk-ant-oat-refreshed", "expires_in": 3600}

    def profile_response(request, timeout):
        assert request.get_header("Authorization") == "Bearer sk-ant-oat-refreshed"
        assert request.get_header("Anthropic-beta") == "oauth-2025-04-20"
        if profile_failure:
            raise URLError("profile temporarily unavailable")
        return FakeResponse(b'{"organization":{"organization_type":"claude_pro"}}')

    monkeypatch.setattr(http, "urlopen", profile_response)
    monkeypatch.setattr(anthropic, "post_json", fake_post_json)
    refreshed = await anthropic_client().refresh(
        SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
            access_token="sk-ant-oat-old",
            refresh_token="old-refresh",
            expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
        )
    )

    assert refreshed.access_token == "sk-ant-oat-refreshed"
    assert refreshed.refresh_token == "old-refresh"
    assert refreshed.safe_metadata().get("plan") == (None if profile_failure else "Pro")


@pytest.mark.asyncio
async def test_openai_device_code_flow(monkeypatch) -> None:
    posted = []

    async def fake_post_json(url, payload, *, operation):
        posted.append((url, payload))
        if url.endswith("/usercode"):
            return {
                "device_auth_id": "private-id",
                "usercode": "ABCD-EFGH",
                "interval": "5",
            }
        return {
            "authorization_code": "approved-code",
            "code_verifier": "provider-verifier",
        }

    async def fake_post_form(url, payload, *, operation):
        assert url == openai.TOKEN_URL
        assert payload == {
            "grant_type": "authorization_code",
            "client_id": openai.CLIENT_ID,
            "code": "approved-code",
            "code_verifier": "provider-verifier",
            "redirect_uri": "https://auth.openai.com/deviceauth/callback",
        }
        return {
            "id_token": openai_access_token(
                email="plus@example.test",
                plan={
                    "chatgpt_plan_type": "plus",
                    "chatgpt_subscription_active_until": "2026-12-01T00:00:00+00:00",
                },
            ),
            "access_token": openai_access_token(None),
            "refresh_token": "refresh-token",
        }

    monkeypatch.setattr(openai, "post_json", fake_post_json)
    monkeypatch.setattr(openai, "post_form", fake_post_form)
    client = openai_client()
    started = await client.start(SubscriptionOAuthProvider.OPENAI_CODEX)
    assert started.authorization_url == "https://auth.openai.com/codex/device"
    assert started.user_code == "ABCD-EFGH"
    assert started.expires_at > datetime.now(tz=UTC)
    completed = await client.complete(
        SubscriptionOAuthProvider.OPENAI_CODEX,
        flow_payload=started.flow_payload,
        authorization_response="",
    )
    assert completed.account_id == "acct_123"
    assert completed.account_email == "plus@example.test"
    assert completed.safe_metadata() == {
        "account_email": "plus@example.test",
        "workspace_id": "acct_123",
        "workspace_name": "Personal",
        "plan": "Plus",
        "renews_at": "2026-12-01T00:00:00+00:00",
    }
    assert posted == [
        (f"{openai.DEVICE_AUTH_URL}/usercode", {"client_id": openai.CLIENT_ID}),
        (
            f"{openai.DEVICE_AUTH_URL}/token",
            {"device_auth_id": "private-id", "user_code": "ABCD-EFGH"},
        ),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 429, 500])
async def test_openai_device_approval_pending_and_failure(monkeypatch, status) -> None:
    async def fake_post_json(*args, **kwargs):
        cause = HTTPError("https://auth.openai.com", status, "private", None, None)
        raise SubscriptionOAuthProviderError("Provider failure") from cause

    monkeypatch.setattr(openai, "post_json", fake_post_json)
    expected = ValueError if status in (403, 404) else SubscriptionOAuthProviderError
    with pytest.raises(expected):
        await openai_client().complete(
            SubscriptionOAuthProvider.OPENAI_CODEX,
            flow_payload={"device_auth_id": "id", "user_code": "code"},
            authorization_response="ignored-browser-input",
        )


@pytest.mark.asyncio
async def test_openai_refresh_replaces_tokens(monkeypatch) -> None:
    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        assert url == openai.TOKEN_URL
        assert payload["refresh_token"] == "old-refresh"
        assert operation == "OpenAI subscription token refresh"
        return {
            "access_token": openai_access_token("acct_refreshed"),
            "refresh_token": "new-refresh",
        }

    monkeypatch.setattr(openai, "post_json", fake_post_json)
    refreshed = await openai_client().refresh(
        SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.OPENAI_CODEX,
            access_token=openai_access_token("acct_old"),
            refresh_token="old-refresh",
            expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
            account_id="acct_old",
        )
    )

    assert refreshed.refresh_token == "new-refresh"
    assert refreshed.account_id == "acct_refreshed"


@pytest.mark.asyncio
async def test_openai_refresh_retains_omitted_rotating_fields(monkeypatch) -> None:
    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        return {"access_token": openai_access_token(None)}

    monkeypatch.setattr(openai, "post_json", fake_post_json)
    refreshed = await openai_client().refresh(
        SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.OPENAI_CODEX,
            access_token=openai_access_token("acct_existing"),
            refresh_token="existing-refresh",
            expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
            account_id="acct_existing",
        )
    )

    assert refreshed.refresh_token == "existing-refresh"
    assert refreshed.account_id == "acct_existing"


@pytest.mark.asyncio
async def test_openai_refresh_without_id_token_reads_the_plan_from_the_access_token(
    monkeypatch,
) -> None:
    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        return {
            "access_token": openai_access_token(
                plan={
                    "chatgpt_plan_type": "pro",
                    "chatgpt_subscription_active_until": "2026-12-01T00:00:00Z",
                }
            ),
            "refresh_token": "rotated-refresh",
        }

    monkeypatch.setattr(openai, "post_json", fake_post_json)
    refreshed = await openai_client().refresh(
        SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.OPENAI_CODEX,
            access_token=openai_access_token(),
            refresh_token="existing-refresh",
            expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
            account_id="acct_123",
        )
    )

    assert refreshed.safe_metadata() == {
        "workspace_id": "acct_123",
        "workspace_name": "Personal",
        "plan": "Pro",
        "renews_at": "2026-12-01T00:00:00+00:00",
    }


def meta_mint_response(**overrides: object) -> dict[str, object]:
    return {
        "api_key": "meta-minted-key",
        "user_email": "muse@example.test",
        "is_subs_active": True,
        "subs_tier_name": "Power Usage",
        **overrides,
    }


@pytest.mark.asyncio
async def test_meta_device_code_flow_mints_the_subscription_key(monkeypatch) -> None:
    forms: list[tuple[str, dict[str, str]]] = []
    mints: list[tuple[str, dict[str, object], dict[str, str] | None]] = []

    async def fake_post_form(url, payload, *, operation):  # noqa: ANN001, ANN202
        forms.append((url, payload))
        if url == meta.DEVICE_AUTHORIZATION_URL:
            return {
                "device_code": "private-device-code",
                "user_code": "BLXG-CHNZ",
                "verification_uri": "https://auth.meta.com/oauth/device/",
                "verification_uri_complete": "https://auth.meta.com/oauth/device/?code=BLXG-CHNZ",
                "expires_in": 600,
                "interval": 5,
            }
        return {"access_token": "meta-sign-in-token", "token_type": "bearer"}

    async def fake_post_json(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        mints.append((url, payload, headers))
        return meta_mint_response()

    monkeypatch.setattr(meta, "post_form", fake_post_form)
    monkeypatch.setattr(meta, "post_json", fake_post_json)
    client = meta_client()
    started = await client.start(SubscriptionOAuthProvider.META_MUSE)
    completed = await client.complete(
        SubscriptionOAuthProvider.META_MUSE,
        flow_payload=started.flow_payload,
        authorization_response="",
    )

    assert (
        started.authorization_url
        == "https://auth.meta.com/oauth/device/?code=BLXG-CHNZ"
    )
    assert started.user_code == "BLXG-CHNZ"
    assert started.flow_payload == {"device_code": "private-device-code"}
    assert forms == [
        (meta.DEVICE_AUTHORIZATION_URL, {"client_id": meta.CLIENT_ID}),
        (
            meta.TOKEN_URL,
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": "private-device-code",
                "client_id": meta.CLIENT_ID,
            },
        ),
    ]
    assert mints == [
        (
            "https://api.meta.ai/muse-code/key",
            {},
            {"Authorization": "Bearer meta-sign-in-token", "x-api-version": "1.0.0"},
        )
    ]
    assert completed.provider is SubscriptionOAuthProvider.META_MUSE
    assert completed.access_token == "meta-minted-key"
    assert completed.refresh_token == "meta-sign-in-token"
    assert completed.account_email == "muse@example.test"
    assert completed.expires_at > datetime.now(tz=UTC) + timedelta(hours=11)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error_code", "expected", "message"),
    [
        ("authorization_pending", ValueError, "still pending"),
        ("slow_down", ValueError, "still pending"),
        ("access_denied", ValueError, "declined"),
        ("expired_token", ValueError, "expired"),
        (None, SubscriptionOAuthProviderError, "Provider failure"),
    ],
)
async def test_meta_device_approval_errors(
    monkeypatch, error_code, expected, message
) -> None:
    async def fake_post_form(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise SubscriptionOAuthProviderError("Provider failure", error_code=error_code)

    monkeypatch.setattr(meta, "post_form", fake_post_form)
    with pytest.raises(expected, match=message):
        await meta_client().complete(
            SubscriptionOAuthProvider.META_MUSE,
            flow_payload={"device_code": "code"},
            authorization_response="",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [False, None])
async def test_meta_mint_refuses_an_account_without_an_active_plan(
    monkeypatch, active
) -> None:
    async def fake_post_json(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        return meta_mint_response(is_subs_active=active)

    monkeypatch.setattr(meta, "post_json", fake_post_json)
    with pytest.raises(ValueError, match="no active Muse Code subscription"):
        await meta.mint_credential("meta-sign-in-token")


@pytest.mark.asyncio
async def test_meta_refresh_of_a_lapsed_plan_is_a_provider_failure(monkeypatch) -> None:
    async def fake_post_json(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        return meta_mint_response(is_subs_active=False)

    monkeypatch.setattr(meta, "post_json", fake_post_json)
    with pytest.raises(SubscriptionOAuthProviderError, match="no active Muse Code"):
        await meta_client().refresh(
            SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.META_MUSE,
                access_token="meta-minted-key",
                refresh_token="meta-sign-in-token",
                expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
            )
        )


@pytest.mark.asyncio
async def test_meta_refresh_mints_a_new_key_from_the_sign_in_token(monkeypatch) -> None:
    async def fake_post_json(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        assert headers["Authorization"] == "Bearer meta-sign-in-token"
        return meta_mint_response(api_key="meta-reminted-key")

    monkeypatch.setattr(meta, "post_json", fake_post_json)
    refreshed = await meta_client().refresh(
        SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.META_MUSE,
            access_token="meta-minted-key",
            refresh_token="meta-sign-in-token",
            expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
        )
    )

    assert refreshed.access_token == "meta-reminted-key"
    assert refreshed.refresh_token == "meta-sign-in-token"
    assert refreshed.expires_at > datetime.now(tz=UTC)


@pytest.mark.asyncio
async def test_provider_client_rejects_unknown_provider() -> None:
    client = openai_client()
    with pytest.raises(ValueError, match="Unsupported"):
        await client.start("unknown")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported"):
        await client.complete(
            "unknown",  # type: ignore[arg-type]
            flow_payload={},
            authorization_response="authorization-code",
        )
    with pytest.raises(ValueError, match="Unsupported"):
        await client.refresh(
            SubscriptionOAuthCredential(
                provider="unknown",  # type: ignore[arg-type]
                access_token="access",
                refresh_token="refresh",
                expires_at=datetime.now(tz=UTC),
            )
        )


def test_provider_client_rejects_duplicate_connections() -> None:
    with pytest.raises(ValueError, match="Duplicate"):
        SubscriptionOAuthClient(
            (OpenAIOAuthConnection(), OpenAIOAuthConnection()),
        )


@pytest.mark.asyncio
async def test_completion_validates_response_and_state() -> None:
    client = anthropic_client()
    flow = {"code_verifier": "verifier", "state": "expected"}
    with pytest.raises(ValueError, match="required"):
        await client.complete(
            SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
            flow_payload=flow,
            authorization_response=" ",
        )
    with pytest.raises(ValueError, match="state does not match"):
        await client.complete(
            SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
            flow_payload=flow,
            authorization_response="code#different",
        )


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):  # noqa: ANN002
        return False

    def read(self) -> bytes:
        return self.body


@pytest.mark.asyncio
async def test_post_helpers_encode_provider_requests(monkeypatch) -> None:
    requests: list[tuple[str, bytes, str, str]] = []

    def fake_request(
        url: str,
        data: bytes,
        content_type: str,
        operation: str,
        headers: dict[str, str] | None = None,
    ) -> dict[str, object]:
        requests.append((url, data, content_type, operation, headers))
        return {"ok": True}

    monkeypatch.setattr(http, "request_json", fake_request)
    assert await http.post_json(
        "https://example.test/json",
        {"grant_type": "refresh_token"},
        operation="JSON test",
    ) == {"ok": True}
    assert await http.post_json(
        "https://example.test/authorized",
        {},
        operation="Header test",
        headers={"Authorization": "Bearer token"},
    ) == {"ok": True}
    assert await http.post_form(
        "https://example.test/form",
        {"code": "a b"},
        operation="Form test",
        headers={"User-Agent": "Editor/1.0"},
    ) == {"ok": True}
    assert requests == [
        (
            "https://example.test/json",
            b'{"grant_type": "refresh_token"}',
            "application/json",
            "JSON test",
            None,
        ),
        (
            "https://example.test/authorized",
            b"{}",
            "application/json",
            "Header test",
            {"Authorization": "Bearer token"},
        ),
        (
            "https://example.test/form",
            b"code=a+b",
            "application/x-www-form-urlencoded",
            "Form test",
            {"User-Agent": "Editor/1.0"},
        ),
    ]


def test_request_json_decodes_success_and_sanitizes_failures(monkeypatch) -> None:
    def succeed(request, timeout):  # noqa: ANN001, ANN202
        assert request.get_header("User-agent") == "Dari/1.0"
        assert timeout == 30
        return FakeResponse(b'{"ok":true}')

    monkeypatch.setattr(http, "urlopen", succeed)
    assert http.request_json(
        "https://example.test", b"{}", "application/json", "Test"
    ) == {"ok": True}

    monkeypatch.setattr(http, "urlopen", lambda request, timeout: FakeResponse(b"[]"))
    with pytest.raises(SubscriptionOAuthProviderError, match="invalid response"):
        http.request_json("https://example.test", b"{}", "application/json", "Test")

    monkeypatch.setattr(
        http,
        "urlopen",
        lambda request, timeout: FakeResponse(b"not-json"),
    )
    with pytest.raises(SubscriptionOAuthProviderError, match="invalid response"):
        http.request_json("https://example.test", b"{}", "application/json", "Test")

    monkeypatch.setattr(
        http,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(
            HTTPError(
                "https://example.test",
                401,
                "unauthorized",
                hdrs=None,
                fp=BytesIO(b"private provider detail"),
            )
        ),
    )
    with pytest.raises(SubscriptionOAuthProviderError, match="status 401") as failed:
        http.request_json("https://example.test", b"{}", "application/json", "Test")
    assert failed.value.error_code is None

    monkeypatch.setattr(
        http,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(
            HTTPError(
                "https://example.test",
                400,
                "bad request",
                hdrs=None,
                fp=BytesIO(b'{"error":"authorization_pending","detail":"private"}'),
            )
        ),
    )
    with pytest.raises(SubscriptionOAuthProviderError, match="status 400") as pending:
        http.request_json("https://example.test", b"{}", "application/json", "Test")
    assert pending.value.error_code == "authorization_pending"
    assert "private" not in str(pending.value)

    monkeypatch.setattr(
        http,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(URLError("private")),
    )
    with pytest.raises(SubscriptionOAuthProviderError, match="could not reach"):
        http.request_json("https://example.test", b"{}", "application/json", "Test")


def test_token_and_authorization_helpers_validate_provider_payloads() -> None:
    assert authorization.parse_authorization_response("code#state") == ("code", "state")
    assert authorization.parse_authorization_response("code=abc&state=def") == (
        "abc",
        "def",
    )
    assert authorization.parse_authorization_response("plain-code") == (
        "plain-code",
        None,
    )
    assert authorization.parse_authorization_response("http://[") == (
        "http://[",
        None,
    )
    with pytest.raises(ValueError, match="required"):
        authorization.parse_authorization_response(" ")
    assert tokens.positive_int("7", default=2) == 7
    assert tokens.positive_int("bad", default=2) == 2
    assert tokens.positive_int(None, default=2) == 2
    with pytest.raises(SubscriptionOAuthProviderError, match="incomplete"):
        tokens.positive_int(None, default=None)
    with pytest.raises(
        SubscriptionOAuthProviderError,
        match="account identifier",
    ):
        openai.credential_from_token(
            {"access_token": "not-a-jwt", "refresh_token": "r", "expires_in": 1}
        )
    with pytest.raises(SubscriptionOAuthProviderError, match="incomplete"):
        openai.credential_from_token(
            {"access_token": openai_access_token(), "expires_in": 1}
        )
    assert tokens.jwt_payload("a.!.b") is None
    assert tokens.jwt_payload(f"a.{encoding.url_safe_base64(b'[]')}.b") is None
    with pytest.raises(
        SubscriptionOAuthProviderError,
        match="missing its expiration",
    ):
        openai.credential_from_token(
            {
                "access_token": (
                    "a." + encoding.url_safe_base64(b'{"exp": 1e999}') + ".b"
                ),
                "refresh_token": "refresh",
            },
            fallback_account_id="acct_123",
        )


@pytest.mark.asyncio
async def test_meta_keeps_the_sign_in_refresh_token_and_remints_after_sign_in_expiry(
    monkeypatch,
) -> None:
    forms: list[dict[str, str]] = []
    bearers: list[str] = []

    async def fake_post_form(url, payload, *, operation):  # noqa: ANN001, ANN202
        forms.append(payload)
        if payload["grant_type"] == "refresh_token":
            return {"access_token": "meta-sign-in-token-2", "expires_in": 3600}
        return {
            "access_token": "meta-sign-in-token",
            "refresh_token": "meta-sign-in-refresh",
            "expires_in": 3600,
        }

    async def fake_post_json(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        bearers.append(headers["Authorization"])
        return meta_mint_response()

    monkeypatch.setattr(meta, "post_form", fake_post_form)
    monkeypatch.setattr(meta, "post_json", fake_post_json)
    client = meta_client()
    completed = await client.complete(
        SubscriptionOAuthProvider.META_MUSE,
        flow_payload={"device_code": "code"},
        authorization_response="",
    )
    refreshed = await client.refresh(completed)

    assert completed.refresh_token == "refresh:meta-sign-in-refresh"
    assert forms[-1] == {
        "grant_type": "refresh_token",
        "refresh_token": "meta-sign-in-refresh",
        "client_id": meta.CLIENT_ID,
    }
    assert bearers == ["Bearer meta-sign-in-token", "Bearer meta-sign-in-token-2"]
    assert refreshed.refresh_token == "refresh:meta-sign-in-refresh"


async def test_opencode_go_device_flow_signs_in_to_the_go_workspace(
    monkeypatch,
) -> None:
    posts: list[tuple[str, dict]] = []
    token_responses = [
        SubscriptionOAuthProviderError("pending", error_code="authorization_pending"),
        {
            "access_token": "oc-access",
            "refresh_token": "oc-refresh",
            "expires_in": 2592000,
            "org_id": "org_go",
        },
        {
            "access_token": "oc-access-2",
            "refresh_token": "oc-refresh-2",
            "expires_in": 60,
        },
    ]

    async def fake_post_json(url, payload, *, operation, headers=None):
        posts.append((url, payload))
        if url == opencode.DEVICE_CODE_URL:
            return {
                "device_code": "dev-1",
                "user_code": "ABCD-EFGH",
                "verification_uri_complete": "/console/device?user_code=ABCD-EFGH&client_id=opencode-cli",
                "expires_in": 600,
                "interval": 5,
            }
        response = token_responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    async def fake_get_json(url, *, operation, headers=None):
        assert headers == {"Authorization": "Bearer oc-access"} or headers == {
            "Authorization": "Bearer oc-access-2"
        }
        return {"id": "user_1", "email": "dev@example.com"}

    monkeypatch.setattr(opencode, "post_json", fake_post_json)
    monkeypatch.setattr(opencode, "get_json", fake_get_json)
    connection = OpenCodeGoConnection()

    started = await connection.start()
    assert started.authorization_url == (
        "https://opencode.ai/console/device?user_code=ABCD-EFGH&client_id=opencode-cli"
    )
    assert started.user_code == "ABCD-EFGH"
    assert posts[0][1] == {"client_id": "opencode-cli", "supports_org_scope": True}

    with pytest.raises(ValueError, match="still pending"):
        await connection.complete(
            flow_payload=started.flow_payload, authorization_response=""
        )
    credential = await connection.complete(
        flow_payload=started.flow_payload, authorization_response=""
    )
    assert credential.provider == SubscriptionOAuthProvider.OPENCODE_GO
    assert (credential.access_token, credential.refresh_token) == (
        "oc-access",
        "oc-refresh",
    )
    assert credential.account_id == "org_go"
    assert credential.account_email == "dev@example.com"
    assert posts[-1][1] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": "dev-1",
        "client_id": "opencode-cli",
    }

    # A refresh that omits the workspace keeps the one the sign-in chose.
    refreshed = await connection.refresh(credential)
    assert (refreshed.access_token, refreshed.account_id) == ("oc-access-2", "org_go")
    assert posts[-1][1] == {
        "grant_type": "refresh_token",
        "refresh_token": "oc-refresh",
        "client_id": "opencode-cli",
    }


def test_opencode_go_usage_report_reads_every_window() -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    usage = opencode.go_usage_from_report(
        {
            "usage": {
                "rolling": {
                    "status": "ok",
                    "percent": 42,
                    "resetsAt": "2026-10-24T17:00:00.000Z",
                },
                "weekly": {
                    "status": "ok",
                    "percent": 18,
                    "resetsAt": "2026-10-27T00:00:00.000Z",
                },
                # Go refuses on a window it reports rate-limited.
                "monthly": {
                    "status": "rate-limited",
                    "percent": 99.6,
                    "resetsAt": "2026-11-01T00:00:00.000Z",
                },
            }
        },
        now=now,
    )
    assert usage is not None
    assert [(window.minutes, window.utilization) for window in usage.windows] == [
        (300, 0.42),
        (10080, 0.18),
        (43200, 1.0),
    ]
    assert usage.resets_at == datetime(2026, 11, 1, tzinfo=UTC)
    assert opencode.go_usage_from_report({"usage": {}}, now=now) is None


@pytest.mark.asyncio
async def test_opencode_go_usage_is_read_for_the_plans_workspace(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, str] | None]] = []

    async def fake_get_json(url, *, operation, headers=None, timeout=30):  # noqa: ANN001, ANN202
        calls.append((url, headers, timeout))
        return {
            "usage": {
                "weekly": {
                    "status": "ok",
                    "percent": 50,
                    "resetsAt": "2999-01-01T00:00:00Z",
                }
            }
        }

    monkeypatch.setattr(opencode, "get_json", fake_get_json)
    usage = await opencode.read_go_usage("oc-access", "wrk_go")
    assert calls == [
        (
            "https://opencode.ai/zen/go/v1/usage",
            {"Authorization": "Bearer oc-access", "x-opencode-org-id": "wrk_go"},
            # The accounts view waits on this read.
            8,
        )
    ]
    assert usage is not None and usage.utilization == 0.5


def test_token_pass_usage_is_spent_credit_out_of_the_monthly_grant() -> None:
    now = datetime(2026, 11, 22, tzinfo=UTC)
    usage = vercel.token_pass_usage_from_credits(
        {
            "balance": "10",
            "token_pass": {"remaining": "112.50", "resets_at": "2026-12-01T00:00:00.000Z"},
        },
        now=now,
    )
    assert usage is not None
    assert [(window.minutes, window.utilization) for window in usage.windows] == [
        (43200, 0.25)
    ]
    assert usage.resets_at == datetime(2026, 12, 1, tzinfo=UTC)
    spent = {"token_pass": {"remaining": "0", "resets_at": "2026-12-01T00:00:00Z"}}
    assert vercel.token_pass_usage_from_credits(spent, now=now).utilization == 1.0
    # No active pass, or a balance Vercel cannot read right now.
    assert vercel.token_pass_usage_from_credits({"token_pass": None}, now=now) is None
    unread = {"token_pass": {"remaining": None, "resets_at": "2026-12-01T00:00:00Z"}}
    assert vercel.token_pass_usage_from_credits(unread, now=now) is None


@pytest.mark.asyncio
async def test_token_pass_usage_is_read_with_the_pass_key(monkeypatch) -> None:
    calls = []

    async def fake_get_json(url, *, operation, headers=None, timeout=30):  # noqa: ANN001, ANN202
        calls.append((url, headers, timeout))
        return {"token_pass": {"remaining": "75", "resets_at": "2999-01-01T00:00:00Z"}}

    monkeypatch.setattr(vercel, "get_json", fake_get_json)
    usage = await vercel.read_token_pass_usage("vck_pass", None)
    assert calls == [
        ("https://ai-gateway.vercel.sh/v1/credits", {"Authorization": "Bearer vck_pass"}, 8)
    ]
    assert usage is not None and usage.utilization == 0.5


@pytest.mark.asyncio
async def test_github_copilot_device_flow_buys_copilot_tokens_with_the_github_token(
    monkeypatch,
) -> None:
    forms: list[tuple[str, dict, dict | None]] = []
    gets: list[tuple[str, dict | None]] = []
    token_responses = [
        # GitHub answers a pending approval with 200 and an error body.
        {"error": "authorization_pending"},
        {"access_token": "gho_github", "token_type": "bearer"},
    ]
    copilot_expiry = int((datetime.now(tz=UTC) + timedelta(minutes=30)).timestamp())

    async def fake_post_form(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        forms.append((url, payload, headers))
        if url == github.DEVICE_CODE_URL:
            return {
                "device_code": "gh-device",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            }
        return token_responses.pop(0)

    async def fake_get_json(url, *, operation, headers=None):  # noqa: ANN001, ANN202
        gets.append((url, headers))
        if url == github.USER_URL:
            return {"login": "octocat", "email": None}
        return {
            "token": "tid=1;exp=2;proxy-ep=proxy.individual.githubcopilot.com;",
            "expires_at": copilot_expiry,
        }

    monkeypatch.setattr(github, "post_form", fake_post_form)
    monkeypatch.setattr(github, "get_json", fake_get_json)
    connection = GitHubCopilotOAuthConnection()

    started = await connection.start()
    assert started.authorization_url == "https://github.com/login/device"
    assert started.user_code == "ABCD-1234"
    assert forms[0][1] == {"client_id": "Iv1.b507a08c87ecfe98", "scope": "read:user"}

    with pytest.raises(ValueError, match="still pending"):
        await connection.complete(
            flow_payload=started.flow_payload, authorization_response=""
        )
    credential = await connection.complete(
        flow_payload=started.flow_payload, authorization_response=""
    )
    assert forms[-1][1] == {
        "client_id": "Iv1.b507a08c87ecfe98",
        "device_code": "gh-device",
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }
    assert credential.provider is SubscriptionOAuthProvider.GITHUB_COPILOT
    assert credential.access_token.startswith("tid=1;")
    assert credential.refresh_token == "gho_github"
    assert credential.expires_at == datetime.fromtimestamp(
        copilot_expiry, tz=UTC
    ) - timedelta(minutes=5)
    # A private email leaves the login to name the account.
    assert credential.account_email == "octocat"
    token_headers = dict(gets)["https://api.github.com/copilot_internal/v2/token"]
    assert token_headers == {
        "Authorization": "Bearer gho_github",
        "User-Agent": "GitHubCopilotChat/0.35.0",
        "Editor-Version": "vscode/1.107.0",
        "Editor-Plugin-Version": "copilot-chat/0.35.0",
        "Copilot-Integration-Id": "vscode-chat",
    }

    gets.clear()
    refreshed = await connection.refresh(credential)
    assert [url for url, _ in gets] == [github.COPILOT_TOKEN_URL]
    assert refreshed.refresh_token == "gho_github"
    assert refreshed.account_email == credential.account_email


@pytest.mark.asyncio
async def test_github_copilot_refusal_says_what_github_said(monkeypatch) -> None:
    def refuse(request, timeout):  # noqa: ANN001, ANN202
        raise HTTPError(
            request.full_url,
            403,
            "Forbidden",
            {},
            BytesIO(b'{"message": "Copilot is not enabled for this account"}'),
        )

    monkeypatch.setattr("agent_host.execution.oauth_connections.http.urlopen", refuse)

    with pytest.raises(
        SubscriptionOAuthProviderError,
        match="GitHub says: Copilot is not enabled for this account",
    ):
        await github.copilot_credential("gho_github")


@pytest.mark.asyncio
async def test_xai_grok_refresh_keeps_an_unrotated_refresh_token(monkeypatch) -> None:
    forms: list[dict] = []
    id_token = ".".join(
        (
            encoding.url_safe_base64(b'{"alg":"none"}'),
            encoding.url_safe_base64(b'{"email":"grok@example.test"}'),
            "signature",
        )
    )
    token_responses = [
        SubscriptionOAuthProviderError("pending", error_code="authorization_pending"),
        {
            "access_token": "xai-access",
            "refresh_token": "xai-refresh",
            "id_token": id_token,
            "expires_in": 3600,
        },
        {"access_token": "xai-access-2"},
    ]

    async def fake_post_form(url, payload, *, operation, headers=None):  # noqa: ANN001, ANN202
        forms.append(payload)
        if url == xai.DEVICE_CODE_URL:
            return {
                "device_code": "xai-device",
                "user_code": "GROK-1234",
                "verification_uri": "https://accounts.x.ai/device",
                "verification_uri_complete": "https://accounts.x.ai/device?code=GROK-1234",
                "expires_in": 600,
            }
        response = token_responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(xai, "post_form", fake_post_form)
    connection = XaiGrokOAuthConnection()
    started = await connection.start()
    assert started.authorization_url == "https://accounts.x.ai/device?code=GROK-1234"
    assert forms[0] == {"client_id": xai.CLIENT_ID, "scope": xai.SCOPE}

    with pytest.raises(ValueError, match="still pending"):
        await connection.complete(
            flow_payload=started.flow_payload, authorization_response=""
        )
    credential = await connection.complete(
        flow_payload=started.flow_payload, authorization_response=""
    )
    assert credential.provider is SubscriptionOAuthProvider.XAI_GROK
    assert credential.account_email == "grok@example.test"

    refreshed = await connection.refresh(credential)
    assert forms[-1] == {
        "grant_type": "refresh_token",
        "client_id": xai.CLIENT_ID,
        "refresh_token": "xai-refresh",
    }
    assert (refreshed.access_token, refreshed.refresh_token) == (
        "xai-access-2",
        "xai-refresh",
    )
    # A token without a stated lifetime lasts xAI's default hour.
    assert refreshed.expires_at > datetime.now(tz=UTC) + timedelta(minutes=59)
    # The refresh carries no ID token; the signed-in account stays.
    assert refreshed.account_email == "grok@example.test"


@pytest.mark.asyncio
async def test_vercel_token_pass_stores_the_pasted_key_without_refresh() -> None:
    client = SubscriptionOAuthClient((VercelTokenPassConnection(),))
    started = await client.start(SubscriptionOAuthProvider.VERCEL_TOKEN_PASS)
    # The CLI opens the page where a Token Pass key is created.
    assert started.authorization_url.startswith("https://vercel.com/")
    assert started.user_code is None

    with pytest.raises(ValueError, match="Token Pass"):
        await client.complete(
            SubscriptionOAuthProvider.VERCEL_TOKEN_PASS,
            flow_payload=started.flow_payload,
            authorization_response="not a key",
        )
    credential = await client.complete(
        SubscriptionOAuthProvider.VERCEL_TOKEN_PASS,
        flow_payload=started.flow_payload,
        authorization_response="  vck_token_pass  ",
    )
    assert credential.access_token == "vck_token_pass"
    assert credential.expires_at > datetime.now(tz=UTC) + timedelta(days=365)
    assert await client.refresh(credential) == credential


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("organization", "expected"),
    [
        (
            {"uuid": "org-team", "name": "Mupt", "organization_type": "claude_team"},
            ("org-team", "Mupt"),
        ),
        (
            {
                "uuid": "org-me",
                "name": "max@example.test's Organization",
                "organization_type": "claude_max",
            },
            ("org-me", "Personal"),
        ),
        (
            {
                "uuid": "org-ultra",
                "name": "max@example.test's Organization",
                "organization_type": "claude_max",
                "plan_display_name": "Ultra",
            },
            ("org-ultra", "Personal"),
        ),
        ({"organization_type": "claude_team"}, (None, None)),
    ],
)
async def test_anthropic_profile_names_the_organization(
    monkeypatch, organization, expected
) -> None:
    async def fake_get_json(url, *, operation, headers=None, timeout=30):  # noqa: ANN001, ANN202
        return {"organization": organization}

    monkeypatch.setattr(anthropic, "get_json", fake_get_json)
    credential = await anthropic.with_profile_plan(
        anthropic.credential_from_token(
            {"access_token": "a", "refresh_token": "r", "expires_in": 60}
        )
    )
    assert (credential.workspace_id, credential.workspace_name) == expected
    if organization.get("plan_display_name"):
        assert credential.plan == "Ultra"



@pytest.mark.asyncio
async def test_openai_names_a_shared_workspace(monkeypatch) -> None:
    looked_up: list[dict[str, str]] = []

    async def fake_get_json(url, *, operation, headers=None, timeout=30):  # noqa: ANN001, ANN202
        assert url == openai.ACCOUNTS_URL
        looked_up.append(headers)
        return {"accounts": {"acct_team": {"account": {"name": "Mupt"}}}}

    monkeypatch.setattr(openai, "get_json", fake_get_json)
    team = SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token="access",
        refresh_token="refresh",
        expires_at=datetime.now(tz=UTC),
        account_id="acct_team",
        plan="Team",
        workspace_id="acct_team",
    )
    named = await openai.with_workspace_name(team)
    assert named.workspace_name == "Mupt"
    assert looked_up[0]["chatgpt-account-id"] == "acct_team"

    # A personal plan is already named, so nothing is looked up.
    personal = replace(team, workspace_name="Personal")
    assert await openai.with_workspace_name(personal) is personal
    assert len(looked_up) == 1

    async def failing_get_json(url, *, operation, headers=None, timeout=30):  # noqa: ANN001, ANN202
        raise SubscriptionOAuthProviderError("unavailable")

    monkeypatch.setattr(openai, "get_json", failing_get_json)
    assert (await openai.with_workspace_name(team)).workspace_name is None
