"""Routing auth and persistence tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
import asyncio
import json

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.db import (
    Base,
    RoutingApiKey,
    RoutingGeneration,
    RoutingProviderCall,
    User,
    build_async_session_factory,
)
from app.auth import VerifiedSupabaseUser
from app.core.pi_executor import PiExecutionRequest, ProviderExecutionError
from app.dependencies import get_verified_user
from app.main import create_app
from app.settings import Settings


class _FakeExecutor:
    def __init__(self) -> None:
        self.routing_ranked_models: list[str] = ["openrouter/openai/gpt-4o-mini"]

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        if (
            request.request.metadata
            and request.request.metadata.get("purpose") == "routing_selection"
        ):
            return {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"ranked_models": self.routing_ranked_models}
                        ),
                    }
                ],
                "api": "openai-responses",
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "usage": {
                    "input": 1,
                    "output": 1,
                    "cacheRead": 0,
                    "cacheWrite": 0,
                    "totalTokens": 2,
                },
                "stopReason": "stop",
                "timestamp": 1780500000000,
            }
        return {
            "role": "assistant",
            "content": [{"type": "text", "text": "tracked"}],
            "api": "openai-responses",
            "provider": "openai",
            "model": "provider-returned-alias",
            "usage": {
                "input": 2,
                "output": 3,
                "cacheRead": 0,
                "cacheWrite": 0,
                "totalTokens": 5,
            },
            "stopReason": "stop",
            "timestamp": 1780500000000,
        }

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        message = await self.complete(request)
        yield {"type": "done", "reason": "stop", "message": message}


class _FailingExecutor:
    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        raise RuntimeError("provider rejected the request")

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        raise RuntimeError("provider rejected the request")


class _CrashingExecutor(_FakeExecutor):
    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        raise ValueError("unexpected orchestration crash")


class _IncompleteStreamExecutor(_FakeExecutor):
    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        message = await self.complete(request)
        yield {"type": "start", "partial": {**message, "content": []}}
        raise ProviderExecutionError(
            message="Provider stream ended before a final event.",
            code="stream_interrupted",
        )


class _ErroredDoneStreamExecutor(_FakeExecutor):
    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        message = {
            **await self.complete(request),
            "stopReason": "error",
        }
        yield {"type": "done", "reason": "error", "message": message}


class _RoutedExecutionFailingExecutor(_FakeExecutor):
    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        if (
            request.request.metadata
            and request.request.metadata.get("purpose") == "routing_selection"
        ):
            return await super().complete(request)
        raise RuntimeError("selected model rejected the request")


def test_routing_api_key_lifecycle_uses_shared_user_table() -> None:
    client, engine = _client()
    try:
        response = client.post(
            "/api/v1/api-keys",
            json={"label": "CI"},
        )
        assert response.status_code == 201
        issued = response.json()
        assert issued["label"] == "CI"
        assert issued["api_key"].startswith("dari_router_")
        assert issued["key_prefix"] == issued["api_key"][:24]

        listed = client.get("/api/v1/api-keys")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["api_keys"]] == [issued["id"]]

        revoked = client.delete(f"/api/v1/api-keys/{issued['id']}")
        assert revoked.status_code == 200
        assert revoked.json()["revoked_at"] is not None

        counts = asyncio.run(_table_counts(client))
        assert counts == (1, 1)
    finally:
        asyncio.run(engine.dispose())


def test_routing_api_key_creation_rejects_long_label() -> None:
    client, engine = _client()
    try:
        response = client.post(
            "/api/v1/api-keys",
            json={"label": "x" * 256},
        )

        assert response.status_code == 400
        payload = response.json()
        assert payload["error"]["code"] == "invalid_request"
        assert payload["error"]["param"] == "label"
    finally:
        asyncio.run(engine.dispose())


def test_auth_config_exposes_browser_login_config() -> None:
    client, engine = _client()
    try:
        response = client.get("/api/v1/auth/config")

        assert response.status_code == 200
        assert response.json() == {
            "supabase_url": "https://supabase.example.test",
            "supabase_publishable_key": "sb_publishable_test",
            "providers": ["google", "email"],
        }
    finally:
        asyncio.run(engine.dispose())


def test_listing_api_keys_registers_shared_user_without_bootstrap() -> None:
    client, engine = _client()
    try:
        response = client.get("/api/v1/api-keys")

        assert response.status_code == 200
        assert response.json() == {"api_keys": []}
        counts = asyncio.run(_table_counts(client))
        assert counts == (1, 0)
    finally:
        asyncio.run(engine.dispose())


def test_routing_user_registration_rejects_email_linked_to_other_subject() -> None:
    client, engine = _client()
    try:
        asyncio.run(
            _insert_user(
                client,
                supabase_user_id="sup_other",
                email="routing@example.test",
            )
        )

        response = client.get("/api/v1/api-keys")

        assert response.status_code == 409
        assert (
            response.json()["detail"] == "Email is already linked to another Dari user."
        )
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_requires_routing_api_key() -> None:
    client, engine = _client()
    try:
        response = client.post(
            "/api/v1/chat/completions",
            headers={"X-Dari-Provider-Api-Key": "provider-key"},
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        assert response.status_code == 401
        payload = response.json()
        assert payload["error"]["type"] == "authentication_error"
        assert payload["error"]["code"] == "invalid_api_key"
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_records_generation_and_provider_call() -> None:
    client, engine = _client()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_auth_db",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "metadata": {"trace": "abc"},
            },
        )

        assert response.status_code == 200
        generation_id = response.headers["X-Generation-Id"]
        assert generation_id.startswith("rgen_")
        assert response.json()["usage"] == {
            "prompt_tokens": 2,
            "completion_tokens": 3,
            "total_tokens": 5,
        }

        generation, provider_call = asyncio.run(
            _generation_records(client, generation_id)
        )
        assert generation.request_id == "req_auth_db"
        assert generation.status == "completed"
        assert generation.requested_model == "openai/gpt-4.1-mini"
        assert generation.selected_model == "openai/gpt-4.1-mini"
        assert generation.prompt_tokens == 2
        assert generation.completion_tokens == 3
        assert generation.total_tokens == 5
        assert generation.metadata_json == {"request_metadata": {"trace": "abc"}}
        assert provider_call.provider == "openai"
        assert provider_call.api == "openai-responses"
        assert provider_call.model == "gpt-4.1-mini"
        assert provider_call.status == "completed"
    finally:
        asyncio.run(engine.dispose())


def test_generation_routes_return_owned_generation_metadata() -> None:
    client, engine = _client()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()
        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_generation_list",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "stream_options": {"include_usage": True},
            },
        )
        generation_id = response.headers["X-Generation-Id"]

        listed = client.get("/api/v1/generations")
        assert listed.status_code == 200
        listed_generations = listed.json()["generations"]
        assert [item["id"] for item in listed_generations] == [generation_id]
        assert listed_generations[0]["request_id"] == "req_generation_list"
        assert listed_generations[0]["requested_model"] == "openai/gpt-4.1-mini"
        assert listed_generations[0]["selected_model"] == "openai/gpt-4.1-mini"
        assert listed_generations[0]["status"] == "completed"
        assert listed_generations[0]["total_tokens"] == 5
        assert listed_generations[0]["request_metadata"] is None
        assert listed_generations[0]["routing"] is None
        assert listed_generations[0]["routing_selection"] is None
        assert listed_generations[0]["stream_options"] == {"include_usage": True}
        assert "metadata_json" not in listed_generations[0]
        assert listed_generations[0]["provider_calls"][0]["provider"] == "openai"
        assert listed_generations[0]["provider_calls"][0]["public_model"] == (
            "openai/gpt-4.1-mini"
        )
        assert "metadata_json" not in listed_generations[0]["provider_calls"][0]

        detail = client.get(f"/api/v1/generation?id={generation_id}")
        assert detail.status_code == 200
        assert detail.json()["id"] == generation_id

        missing = client.get("/api/v1/generation?id=rgen_missing")
        assert missing.status_code == 404
    finally:
        asyncio.run(engine.dispose())


def test_streaming_chat_completions_records_usage() -> None:
    client, engine = _client()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_stream_usage",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
            },
        )

        assert response.status_code == 200
        generation_id = response.headers["X-Generation-Id"]
        assert response.text.rstrip().endswith("data: [DONE]")

        generation, provider_call = asyncio.run(
            _generation_records(client, generation_id)
        )
        assert generation.request_id == "req_stream_usage"
        assert generation.status == "completed"
        assert generation.stream is True
        assert generation.prompt_tokens == 2
        assert generation.completion_tokens == 3
        assert generation.total_tokens == 5
        assert provider_call.status == "completed"
        assert provider_call.prompt_tokens == 2
        assert provider_call.completion_tokens == 3
        assert provider_call.total_tokens == 5
    finally:
        asyncio.run(engine.dispose())


def test_streaming_chat_completions_marks_missing_done_as_failed() -> None:
    client, engine = _client()
    client.app.state.pi_chat_executor = _IncompleteStreamExecutor()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_stream_incomplete",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
            },
        )

        assert response.status_code == 200
        payloads = _sse_payloads(response.text)
        assert payloads[-1]["error"]["code"] == "stream_interrupted"
        assert response.text.rstrip().endswith("data: [DONE]")
        generation, provider_call = asyncio.run(
            _generation_records(client, response.headers["X-Generation-Id"])
        )
        assert generation.status == "failed"
        assert generation.error_code == "stream_interrupted"
        assert provider_call.status == "failed"
        assert provider_call.error_code == "stream_interrupted"
    finally:
        asyncio.run(engine.dispose())


def test_streaming_chat_completions_marks_error_done_as_failed() -> None:
    client, engine = _client()
    client.app.state.pi_chat_executor = _ErroredDoneStreamExecutor()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_stream_error_done",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
            },
        )

        assert response.status_code == 200
        generation, provider_call = asyncio.run(
            _generation_records(client, response.headers["X-Generation-Id"])
        )
        assert generation.status == "failed"
        assert generation.error_code == "provider_execution_failed"
        assert provider_call.status == "failed"
        assert provider_call.error_code == "provider_execution_failed"
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_records_failed_provider_call() -> None:
    client, engine = _client()
    client.app.state.pi_chat_executor = _FailingExecutor()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_failed_provider",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )

        assert response.status_code == 502
        assert response.json()["error"]["message"] == "Provider execution failed."
        generation = asyncio.run(
            _generation_by_request_id(client, "req_failed_provider")
        )
        generation_record, provider_call = asyncio.run(
            _generation_records(client, generation.id)
        )
        assert generation_record.status == "failed"
        assert generation_record.selected_model == "openai/gpt-4.1-mini"
        assert generation_record.error_code == "provider_execution_failed"
        assert provider_call.provider == "openai"
        assert provider_call.api == "openai-responses"
        assert provider_call.model == "gpt-4.1-mini"
        assert provider_call.status == "failed"
        assert provider_call.error_code == "provider_execution_failed"
        assert provider_call.error_message == "Provider execution failed."
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_marks_generation_failed_when_orchestration_crashes() -> None:
    client, engine = _client(raise_server_exceptions=False)
    client.app.state.pi_chat_executor = _CrashingExecutor()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_orchestration_crash",
            },
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )

        assert response.status_code == 500
        generation = asyncio.run(
            _generation_by_request_id(client, "req_orchestration_crash")
        )
        assert generation.status == "failed"
        assert generation.error_code == "internal_error"
        assert generation.error_message == "Routing request failed."
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_records_routed_generation_and_provider_calls() -> None:
    client, engine = _client()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_routed_auth_db",
            },
            json={
                "model": "dari/routing",
                "messages": [{"role": "user", "content": "hello"}],
                "routing": {
                    "candidate_models": [
                        "openrouter/openai/gpt-4o-mini",
                        "anthropic/claude-sonnet-4-5",
                    ],
                    "instructions": "Prefer low latency.",
                },
            },
        )

        assert response.status_code == 200
        generation_id = response.headers["X-Generation-Id"]
        generation = asyncio.run(
            _generation_by_request_id(client, "req_routed_auth_db")
        )
        provider_calls = asyncio.run(_provider_calls(client, generation_id))
        assert generation.id == generation_id
        assert generation.requested_model == "dari/routing"
        assert generation.selected_model == "openrouter/openai/gpt-4o-mini"
        assert generation.metadata_json is not None
        assert generation.metadata_json["routing"] == {
            "candidate_models": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "has_instructions": True,
        }
        assert "Prefer low latency." not in json.dumps(generation.metadata_json)
        assert generation.metadata_json["routing_selection"] == {
            "virtual_model": "dari/routing",
            "selector_model": "openai/gpt-5.4-nano",
            "requested_candidates": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "effective_candidates": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "ranked_models": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "selected_model": "openrouter/openai/gpt-4o-mini",
        }
        calls_by_purpose = {call.purpose: call for call in provider_calls}
        assert set(calls_by_purpose) == {"routing_selection", "model_execution"}
        selector_call = calls_by_purpose["routing_selection"]
        execution_call = calls_by_purpose["model_execution"]
        assert selector_call.provider == "openai"
        assert selector_call.model == "gpt-5.4-nano"
        assert selector_call.total_tokens == 2
        assert execution_call.provider == "openrouter"
        assert execution_call.model == "openai/gpt-4o-mini"
        assert execution_call.total_tokens == 5

        detail = client.get(f"/api/v1/generation?id={generation_id}")
        assert detail.status_code == 200
        assert detail.json()["routing_selection"] == {
            "virtual_model": "dari/routing",
            "selector_model": "openai/gpt-5.4-nano",
            "requested_candidates": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "effective_candidates": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "ranked_models": [
                "openrouter/openai/gpt-4o-mini",
                "anthropic/claude-sonnet-4-5",
            ],
            "selected_model": "openrouter/openai/gpt-4o-mini",
        }
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_records_routed_provider_failure() -> None:
    client, engine = _client()
    client.app.state.pi_chat_executor = _RoutedExecutionFailingExecutor()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()

        response = client.post(
            "/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {issued['api_key']}",
                "X-Dari-Provider-Api-Key": "provider-key",
                "X-Request-Id": "req_routed_failed_provider",
            },
            json={
                "model": "dari/routing",
                "messages": [{"role": "user", "content": "hello"}],
                "routing": {
                    "candidate_models": [
                        "openrouter/openai/gpt-4o-mini",
                        "anthropic/claude-sonnet-4-5",
                    ]
                },
            },
        )

        assert response.status_code == 502
        generation = asyncio.run(
            _generation_by_request_id(client, "req_routed_failed_provider")
        )
        provider_calls = asyncio.run(_provider_calls(client, generation.id))
        assert generation.status == "failed"
        assert generation.selected_model == "openrouter/openai/gpt-4o-mini"
        assert generation.error_code == "provider_execution_failed"
        assert generation.metadata_json is not None
        assert generation.metadata_json["routing_selection"]["selected_model"] == (
            "openrouter/openai/gpt-4o-mini"
        )
        calls_by_purpose = {call.purpose: call for call in provider_calls}
        assert set(calls_by_purpose) == {"routing_selection", "model_execution"}
        assert calls_by_purpose["routing_selection"].status == "completed"
        assert calls_by_purpose["model_execution"].status == "failed"
        assert calls_by_purpose["model_execution"].error_message == (
            "Provider execution failed."
        )
    finally:
        asyncio.run(engine.dispose())


def test_chat_completions_allows_reused_request_id() -> None:
    client, engine = _client()
    try:
        issued = client.post(
            "/api/v1/api-keys",
            json={"label": "Runtime"},
        ).json()
        headers = {
            "Authorization": f"Bearer {issued['api_key']}",
            "X-Dari-Provider-Api-Key": "provider-key",
            "X-Request-Id": "req_retryable_correlation_id",
        }
        payload = {
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
        }

        first = client.post("/api/v1/chat/completions", headers=headers, json=payload)
        second = client.post("/api/v1/chat/completions", headers=headers, json=payload)

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.headers["X-Request-Id"] == "req_retryable_correlation_id"
        assert second.headers["X-Request-Id"] == "req_retryable_correlation_id"
        assert first.headers["X-Generation-Id"] != second.headers["X-Generation-Id"]
        assert (
            asyncio.run(
                _generation_count_by_request_id(
                    client,
                    "req_retryable_correlation_id",
                )
            )
            == 2
        )
    finally:
        asyncio.run(engine.dispose())


def _client(
    *,
    raise_server_exceptions: bool = True,
) -> tuple[TestClient, AsyncEngine]:
    settings = Settings(
        docs_enabled=False,
        openapi_enabled=False,
        log_level="ERROR",
        routing_auth_required=True,
        supabase_url="https://supabase.example.test",
        supabase_publishable_key="sb_publishable_test",
        database_url="postgresql://routing:secret@localhost/routing",
        routing_selector_provider_api_key="selector-key",
    )
    app = create_app(settings)
    app.state.pi_chat_executor = _FakeExecutor()

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    asyncio.run(_create_schema(engine))
    app.state.db_engine = engine
    app.state.db_session_factory = build_async_session_factory(engine)
    app.dependency_overrides[get_verified_user] = lambda: VerifiedSupabaseUser(
        subject="sup_routing_test",
        email="routing@example.test",
        display_name="Routing User",
    )
    return TestClient(app, raise_server_exceptions=raise_server_exceptions), engine


async def _create_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def _table_counts(client: TestClient) -> tuple[int, int]:
    async with client.app.state.db_session_factory() as session:
        users = await session.scalar(select(func.count()).select_from(User))
        keys = await session.scalar(select(func.count()).select_from(RoutingApiKey))
        return int(users or 0), int(keys or 0)


async def _insert_user(
    client: TestClient,
    *,
    supabase_user_id: str,
    email: str,
) -> None:
    async with client.app.state.db_session_factory() as session:
        session.add(
            User(
                id=f"usr_{supabase_user_id}",
                supabase_user_id=supabase_user_id,
                email=email,
            )
        )
        await session.commit()


async def _generation_records(
    client: TestClient,
    generation_id: str,
) -> tuple[RoutingGeneration, RoutingProviderCall]:
    async with client.app.state.db_session_factory() as session:
        generation = await session.get(RoutingGeneration, generation_id)
        provider_call = await session.scalar(
            select(RoutingProviderCall).where(
                RoutingProviderCall.generation_id == generation_id
            )
        )
        if generation is None:
            raise RuntimeError("Generation was not recorded.")
        if provider_call is None:
            raise RuntimeError("Provider call was not recorded.")
        return generation, provider_call


async def _provider_calls(
    client: TestClient,
    generation_id: str,
) -> list[RoutingProviderCall]:
    async with client.app.state.db_session_factory() as session:
        result = await session.scalars(
            select(RoutingProviderCall)
            .where(RoutingProviderCall.generation_id == generation_id)
            .order_by(RoutingProviderCall.created_at, RoutingProviderCall.id)
        )
        return list(result)


async def _generation_by_request_id(
    client: TestClient,
    request_id: str,
) -> RoutingGeneration:
    async with client.app.state.db_session_factory() as session:
        generation = await session.scalar(
            select(RoutingGeneration).where(RoutingGeneration.request_id == request_id)
        )
        if generation is None:
            raise RuntimeError("Generation was not recorded.")
        return generation


async def _generation_count_by_request_id(
    client: TestClient,
    request_id: str,
) -> int:
    async with client.app.state.db_session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(RoutingGeneration)
            .where(RoutingGeneration.request_id == request_id)
        )
        return int(count or 0)


def _sse_payloads(text: str) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for line in text.splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        payloads.append(json.loads(line.removeprefix("data: ")))
    return payloads
