from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from agent_host.contracts import (
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.execution import (
    SubscriptionOAuthClient,
    SubscriptionOAuthProviderError,
)
from agent_host.execution.oauth_connections import (
    VercelTokenPassConnection,
    http,
    tokens,
    vercel,
)


@pytest.mark.asyncio
async def test_provider_client_rejects_unknown_provider() -> None:
    client = SubscriptionOAuthClient((VercelTokenPassConnection(),))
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
            (VercelTokenPassConnection(), VercelTokenPassConnection()),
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


def test_token_helpers_validate_provider_payloads() -> None:
    assert tokens.required_string({"a": "b"}, "a") == "b"
    with pytest.raises(SubscriptionOAuthProviderError, match="incomplete"):
        tokens.required_string({"a": ""}, "a")
    assert tokens.positive_int("7", default=2) == 7
    assert tokens.positive_int("bad", default=2) == 2
    assert tokens.positive_int(None, default=2) == 2
    with pytest.raises(SubscriptionOAuthProviderError, match="incomplete"):
        tokens.positive_int(None, default=None)


def test_token_pass_usage_is_spent_credit_out_of_the_monthly_grant() -> None:
    now = datetime(2026, 11, 22, tzinfo=UTC)
    usage = vercel.token_pass_usage_from_credits(
        {
            "balance": "10",
            "token_pass": {
                "remaining": "112.50",
                "resets_at": "2026-12-01T00:00:00.000Z",
            },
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
        (
            "https://ai-gateway.vercel.sh/v1/credits",
            {"Authorization": "Bearer vck_pass"},
            8,
        )
    ]
    assert usage is not None and usage.utilization == 0.5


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
