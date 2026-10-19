from __future__ import annotations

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
    OpenAIOAuthConnection,
    anthropic,
    authorization,
    encoding,
    http,
    openai,
    tokens,
)


def openai_access_token(
    account_id: str | None = "acct_123", *, email: str | None = None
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
        }
    payload = encoding.url_safe_base64(json.dumps(claims).encode())
    return f"{header}.{payload}.signature"


def openai_client() -> SubscriptionOAuthClientProtocol:
    return SubscriptionOAuthClient((OpenAIOAuthConnection(),))


def anthropic_client() -> SubscriptionOAuthClientProtocol:
    return SubscriptionOAuthClient((AnthropicClaudeCodeOAuthConnection(),))


@pytest.mark.asyncio
async def test_anthropic_pkce_flow_accepts_pasted_code(monkeypatch) -> None:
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
async def test_anthropic_refresh_retains_omitted_refresh_token(monkeypatch) -> None:
    async def fake_post_json(url, payload, *, operation):  # noqa: ANN001, ANN202
        assert url == anthropic.TOKEN_URL
        assert payload["refresh_token"] == "old-refresh"
        assert payload["scope"] == anthropic.CLAUDE_CODE_SCOPES
        assert operation == "Anthropic subscription token refresh"
        return {"access_token": "sk-ant-oat-refreshed", "expires_in": 3600}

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
            "id_token": openai_access_token(email="plus@example.test"),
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
    ) -> dict[str, object]:
        requests.append((url, data, content_type, operation))
        return {"ok": True}

    monkeypatch.setattr(http, "request_json", fake_request)
    assert await http.post_json(
        "https://example.test/json",
        {"grant_type": "refresh_token"},
        operation="JSON test",
    ) == {"ok": True}
    assert await http.post_form(
        "https://example.test/form",
        {"code": "a b"},
        operation="Form test",
    ) == {"ok": True}
    assert requests == [
        (
            "https://example.test/json",
            b'{"grant_type": "refresh_token"}',
            "application/json",
            "JSON test",
        ),
        (
            "https://example.test/form",
            b"code=a+b",
            "application/x-www-form-urlencoded",
            "Form test",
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
    with pytest.raises(SubscriptionOAuthProviderError, match="status 401"):
        http.request_json("https://example.test", b"{}", "application/json", "Test")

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
