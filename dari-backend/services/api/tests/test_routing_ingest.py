"""Tests for the internal routing request ingest and prefix-hit flows."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.routes.internal.routing import ingest_routing_request

from tests.helpers import build_test_client, install_test_supabase_user

INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}
PREFIX_HASH = "a" * 64


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap_org(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Routing Ingest User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=_auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]


def _create_router(
    client,
    *,
    token: str,
    organization_id: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Ingest Router",
        "enabled_models": ["openai/gpt-5.6-sol"],
        "provider_keys": {"openai": "sk-openai"},
    }
    created = client.post(
        f"/v1/organizations/{organization_id}/routers",
        headers=_auth_headers(token),
        json=payload,
    )
    assert created.status_code == 201
    api_key = client.post(
        f"/v1/organizations/{organization_id}/api-keys",
        headers=_auth_headers(token),
        json={"label": "Routing ingest test", "key_type": "routing"},
    )
    assert api_key.status_code == 201
    return {**created.json(), "_routing_api_key": api_key.json()["api_key"]}


def _update_router_retention(
    client,
    *,
    token: str,
    organization_id: str,
    router_id: str,
    zdr: bool,
) -> dict[str, Any]:
    updated = client.patch(
        f"/v1/admin/organizations/{organization_id}/routers/{router_id}/retention",
        headers=_auth_headers(token),
        json={"zdr": zdr},
    )
    assert updated.status_code == 200
    return updated.json()


def _ingest_payload(
    *,
    organization_id: str,
    router_id: str,
    request_id: str = "chatcmpl-ingest-1",
    zdr: bool = False,
) -> dict[str, Any]:
    now = datetime.now(tz=UTC).isoformat()
    usage = {
        "input_tokens": 10,
        "cache_read_tokens": 2000,
        "cache_write_tokens": 500,
        "output_tokens": 40,
        "total_tokens": 2550,
        "input_cost_usd": "0.00003",
        "cache_read_cost_usd": "0.0006",
        "cache_write_cost_usd": "0.001875",
        "output_cost_usd": "0.0006",
        "total_cost_usd": "0.003105",
        "pricing_known": True,
    }
    return {
        "request_id": request_id,
        "organization_id": organization_id,
        "router_id": router_id,
        "api_key_id": None,
        "attributed_user_id": None,
        "received_at": now,
        "completed_at": now,
        "stream": False,
        "zdr": zdr,
        "status": "completed",
        "conversation_id": "c-123",
        "agent_session_id": "session-123",
        "prefix_match_depth": 2,
        "prefix_warm_tokens": 2000,
        "message_count": 3,
        "has_tools": False,
        "selected_model": "openai/gpt-5.6-sol",
        "selected_provider": "openai",
        "provider_key_source": "user",
        "selector_latency_ms": 120,
        "provider_latency_ms": 900,
        "total_latency_ms": 1100,
        "client_request_json": json.dumps(
            {
                "sourceProtocol": "anthropic_messages",
                "model": "dari/routing",
                "items": [
                    {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "text", "text": "hello"}],
                        "contentShape": "string",
                    }
                ],
                "tools": [],
                "generation": {},
                "stream": False,
            },
            separators=(",", ":"),
        ),
        "client_request_format": "interaction_request_v1",
        "client_response_json": '{"object":"chat.completion"}',
        "selector": {
            "selector_model": "openai/gpt-5.4-nano",
            "candidate_models": ["openai/gpt-5.6-sol"],
            "evals": [{"id": "evl_1", "name": "Benchmark"}],
            "cost_estimates": [
                {
                    "model": "openai/gpt-5.6-sol",
                    "warm_tokens": 2000,
                    "pricing_known": True,
                }
            ],
            "previous_model": "openai/gpt-5.6-sol",
            "reason": "warm cache",
            "prompt_json": '{"messages":[]}',
            "output_text": '{"selected_model":"openai/gpt-5.6-sol"}',
            "usage": usage,
        },
        "provider_call": {
            "stop_reason": "stop",
            "usage": usage,
        },
        "prefix_entry": {
            "prefix_hash": PREFIX_HASH,
            "conversation_id": "c-123",
            "model": "openai/gpt-5.6-sol",
            "next_model": "openai/gpt-5.4-mini",
            "message_depth": 4,
            "lease_depth": 3,
            "provider_block_depth": 5,
            "prompt_anchor_depth": 3,
            "input_tokens": 10,
            "cache_read_tokens": 2000,
            "cache_write_tokens": 500,
            "prompt_tokens": 2510,
            "tool_choice_fp": "t" * 64,
            "response_format_fp": "r" * 64,
            "reason": "warm cache",
        },
    }


def _request_observability_metadata() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "item_counts": {
            "total": 3,
            "message": 3,
            "reasoning": 0,
            "tool_call": 0,
            "tool_result": 0,
            "hosted_tool_call": 0,
            "hosted_tool_result": 0,
        },
        "message_role_counts": {
            "system": 1,
            "developer": 0,
            "user": 1,
            "assistant": 1,
        },
        "tool_call_counts": {
            "function": 0,
            "custom": 0,
            "hosted": 0,
        },
        "declared_tool_counts": {
            "total": 0,
            "function": 0,
            "custom": 0,
            "hosted": 0,
        },
        "item_content_modality_counts": {
            "text": 3,
            "image": 0,
        },
        "continuation_state_counts": {
            "total": 0,
            "openai_reasoning": 0,
            "anthropic_thinking": 0,
            "anthropic_redacted_thinking": 0,
            "google_thought_signatures": 0,
        },
        "instructions_present": True,
        "reasoning_history_present": False,
        "prompt_cache_key_present": False,
        "user_present": False,
        "controls": {},
    }


def _stored_object(client, *, organization_id: str, ingest_id: str, kind: str):
    return asyncio.run(
        client.app.state.object_store.get_object_metadata(
            bucket="test-routing-logs",
            object_key=f"routing/{organization_id}/{ingest_id}/{kind}.json",
        )
    )


def _stored_object_bytes(
    client, *, organization_id: str, ingest_id: str, kind: str
) -> bytes:
    async def read() -> bytes:
        chunks = client.app.state.object_store.read_object_chunks(
            bucket="test-routing-logs",
            object_key=f"routing/{organization_id}/{ingest_id}/{kind}.json",
        )
        return b"".join([chunk async for chunk in chunks])

    return asyncio.run(read())


def test_ingest_auth_and_unconfigured_bucket() -> None:
    probe_payload = _ingest_payload(
        organization_id="org_unknown", router_id="rtr_unknown"
    )
    with build_test_client() as client:
        missing_token = client.post("/internal/routing/requests", json=probe_payload)
        wrong_token = client.post(
            "/internal/routing/requests",
            headers={"X-Dari-Internal-Token": "wrong"},
            json=probe_payload,
        )
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.noconfig",
            subject="sup_ingest_noconfig",
            email="ingest-noconfig@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        unconfigured_bucket = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=_ingest_payload(
                organization_id=organization_id, router_id=router["id"]
            ),
        )
        prefix_state_unconfigured = client.post(
            "/internal/routing/prefix-entries",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": organization_id,
                "router_id": router["id"],
                "received_at": datetime.now(tz=UTC).isoformat(),
                "zdr": False,
                "touched_prefix_hash": PREFIX_HASH,
            },
        )

    assert missing_token.status_code == 401
    assert wrong_token.status_code == 401
    assert unconfigured_bucket.status_code == 503
    assert prefix_state_unconfigured.status_code == 503

    with build_test_client(routing_internal_token=None) as client:
        no_internal_auth = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=probe_payload,
        )
    assert no_internal_auth.status_code == 503


def test_ingest_happy_path_idempotency_and_prefix_hits() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.happy",
            subject="sup_ingest_happy",
            email="ingest-happy@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        payload = _ingest_payload(
            organization_id=organization_id, router_id=router["id"]
        )
        payload["source_protocol"] = "anthropic_messages"
        payload["request_metadata"] = _request_observability_metadata()

        ingested = client.post(
            "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
        )
        replayed = client.post(
            "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
        )
        resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "prefix_hashes": [PREFIX_HASH, "f" * 64],
            },
        )
        resolved_by_conversation = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "conversation_id": "c-123",
            },
        )

        assert ingested.status_code == 202
        ingest_id = ingested.json()["id"]
        assert ingest_id.startswith("rreq")
        assert replayed.status_code == 202
        assert replayed.json()["id"] == ingest_id
        title_eligibility = client.post(
            f"/internal/routing/requests/{ingest_id}/conversation-title/eligibility",
            headers=INTERNAL_HEADERS,
            json={
                "trigger": "user_turn",
            },
        )
        assert title_eligibility.status_code == 200
        assert title_eligibility.json() == {"generation": "initial"}
        titled = client.post(
            f"/internal/routing/requests/{ingest_id}/conversation-title",
            headers=INTERNAL_HEADERS,
            json={"title": "Review Routing Cache Logic"},
        )
        retitled = client.post(
            f"/internal/routing/requests/{ingest_id}/conversation-title",
            headers=INTERNAL_HEADERS,
            json={"title": "Replacement Title"},
        )
        assert titled.status_code == 200
        assert titled.json() == {"updated": True}
        assert retitled.json() == {"updated": False}
        listed = client.get(
            f"/v1/organizations/{organization_id}/routers/{router['id']}/requests",
            headers=_auth_headers(token),
        )
        assert listed.status_code == 200
        listed_request = next(
            request
            for request in listed.json()["requests"]
            if request["id"] == ingest_id
        )
        assert listed_request["request_metadata"] == payload["request_metadata"]
        assert listed_request["client_request_format"] == "interaction_request_v1"

        for kind in (
            "client_request",
            "client_response",
            "selector_prompt",
            "selector_output",
        ):
            assert (
                _stored_object(
                    client,
                    organization_id=organization_id,
                    ingest_id=ingest_id,
                    kind=kind,
                )
                is not None
            )

        stored_request = json.loads(
            _stored_object_bytes(
                client,
                organization_id=organization_id,
                ingest_id=ingest_id,
                kind="client_request",
            )
        )
        assert stored_request["sourceProtocol"] == "anthropic_messages"
        assert stored_request["items"][0]["content"][0]["text"] == "hello"
        assert "messages" not in stored_request

        assert resolved.status_code == 200
        assert resolved_by_conversation.status_code == 200
        assert [
            hit["hash"] for hit in resolved_by_conversation.json()["prefix_hits"]
        ] == [PREFIX_HASH]
        body = resolved.json()
        assert body["zdr"] is False
        assert len(body["prefix_hits"]) == 1
        hit = body["prefix_hits"][0]
        assert hit["hash"] == PREFIX_HASH
        assert hit["conversation_id"] == "c-123"
        assert hit["model"] == "openai/gpt-5.6-sol"
        assert hit["next_model"] == "openai/gpt-5.4-mini"
        assert hit["prompt_tokens"] == 2510
        assert hit["provider_block_depth"] == 5
        assert hit["prompt_anchor_depth"] == 3
        assert hit["tool_choice_fp"] == "t" * 64


def test_resolve_orders_tied_conversation_hits_by_depth() -> None:
    # A warm cache read bumps a shallower row's updated_at to the serving
    # turn's clock without rewriting its lease fields, so the touch ties the
    # newest clock with the turn's own deeper write. Conversation resolves
    # must surface the deeper row first: it carries the latest decision.
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.resolve-tie",
            subject="sup_ingest_resolve_tie",
            email="ingest-resolve-tie@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        received_at = datetime.now(tz=UTC).isoformat()

        for request_id, hash, depth in (
            ("chatcmpl-shallow", "b" * 64, 1),
            ("chatcmpl-deep", "c" * 64, 5),
        ):
            payload = _ingest_payload(
                organization_id=organization_id,
                router_id=router["id"],
                request_id=request_id,
            )
            payload["received_at"] = received_at
            payload["completed_at"] = received_at
            payload["prefix_entry"]["prefix_hash"] = hash
            payload["prefix_entry"]["message_depth"] = depth
            ingested = client.post(
                "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
            )
            assert ingested.status_code == 202

        resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "conversation_id": "c-123",
            },
        )
        assert resolved.status_code == 200
        assert [hit["hash"] for hit in resolved.json()["prefix_hits"]] == [
            "c" * 64,
            "b" * 64,
        ]


def test_ingest_discards_malformed_metadata_without_losing_request() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.malformed-metadata",
            subject="sup_ingest_malformed_metadata",
            email="ingest-malformed-metadata@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        payload = _ingest_payload(
            organization_id=organization_id,
            router_id=router["id"],
            request_id="request-malformed-metadata",
        )
        payload["request_metadata"] = {"prompt": "customer secret"}

        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=payload,
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/routers/{router['id']}/requests",
            headers=_auth_headers(token),
        )

    assert ingested.status_code == 202
    assert listed.status_code == 200
    request = listed.json()["requests"][0]
    assert request["request_id"] == "request-malformed-metadata"
    assert request["request_metadata"] == {}


def test_ingest_zdr_router_skips_blobs() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.zdr",
            subject="sup_ingest_zdr",
            email="avyay@mupt.ai",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        retention = _update_router_retention(
            client,
            token=token,
            organization_id=organization_id,
            router_id=router["id"],
            zdr=True,
        )
        assert router["zdr"] is False
        assert retention["zdr"] is True

        resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={"api_key": router["_routing_api_key"]},
        )
        assert resolved.status_code == 200
        assert resolved.json()["zdr"] is True

        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=_ingest_payload(
                organization_id=organization_id,
                router_id=router["id"],
                request_id="chatcmpl-ingest-zdr",
                zdr=True,
            ),
        )
        assert ingested.status_code == 202
        ingest_id = ingested.json()["id"]
        for kind in (
            "client_request",
            "client_response",
            "selector_prompt",
            "selector_output",
        ):
            assert (
                _stored_object(
                    client,
                    organization_id=organization_id,
                    ingest_id=ingest_id,
                    kind=kind,
                )
                is None
            )

        # The content-free prefix entry is still served on resolve.
        resolved_after = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "prefix_hashes": [PREFIX_HASH],
            },
        )
        assert resolved_after.status_code == 200
        assert len(resolved_after.json()["prefix_hits"]) == 1


def test_router_zdr_is_admin_managed() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.crud",
            subject="sup_ingest_crud",
            email="avyay@mupt.ai",
        )
        create_payload = {
            "name": "Ingest Router",
            "enabled_models": ["openai/gpt-5.6-sol"],
            "provider_keys": {"openai": "sk-openai"},
        }
        rejected_create = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={**create_payload, "zdr": True},
        )
        created = _create_router(client, token=token, organization_id=organization_id)
        update_payload = {
            "name": "Ingest Router",
            "enabled_models": ["openai/gpt-5.6-sol"],
            "provider_keys": {},
        }
        rejected_update = client.put(
            f"/v1/organizations/{organization_id}/routers/{created['id']}",
            headers=_auth_headers(token),
            json={**update_payload, "zdr": True},
        )
        enabled = _update_router_retention(
            client,
            token=token,
            organization_id=organization_id,
            router_id=created["id"],
            zdr=True,
        )
        unchanged = client.put(
            f"/v1/organizations/{organization_id}/routers/{created['id']}",
            headers=_auth_headers(token),
            json=update_payload,
        )
        disabled = _update_router_retention(
            client,
            token=token,
            organization_id=organization_id,
            router_id=created["id"],
            zdr=False,
        )

    assert rejected_create.status_code == 422
    assert created["zdr"] is False
    assert rejected_update.status_code == 422
    assert enabled["zdr"] is True
    assert unchanged.status_code == 200
    assert unchanged.json()["zdr"] is True
    assert disabled["zdr"] is False


@pytest.mark.asyncio
async def test_ingest_rejects_oversized_payload() -> None:
    settings = SimpleNamespace(routing_internal_token="internal-token")
    with pytest.raises(HTTPException) as exc_info:
        await ingest_routing_request(
            payload=None,  # type: ignore[arg-type]
            internal_token="internal-token",
            content_length=65 * 1024 * 1024,
            settings=settings,  # type: ignore[arg-type]
            session=None,  # type: ignore[arg-type]
            service=SimpleNamespace(),  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_ingest_requires_content_length() -> None:
    settings = SimpleNamespace(routing_internal_token="internal-token")
    with pytest.raises(HTTPException) as exc_info:
        await ingest_routing_request(
            payload=None,  # type: ignore[arg-type]
            internal_token="internal-token",
            content_length=None,
            settings=settings,  # type: ignore[arg-type]
            session=None,  # type: ignore[arg-type]
            service=SimpleNamespace(),  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 411


def test_resolve_serves_stored_reasons_regardless_of_retention_toggle() -> None:
    # ZDR is enforced at ingest: entries written under ZDR store no reasons.
    # Entries stored before the toggle keep serving as-is.
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.zdr-toggle",
            subject="sup_ingest_zdr_toggle",
            email="avyay@mupt.ai",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=_ingest_payload(
                organization_id=organization_id, router_id=router["id"]
            ),
        )
        assert ingested.status_code == 202

        resolve_body = {
            "api_key": router["_routing_api_key"],
            "prefix_hashes": [PREFIX_HASH],
        }
        before = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json=resolve_body,
        )

        toggled = _update_router_retention(
            client,
            token=token,
            organization_id=organization_id,
            router_id=router["id"],
            zdr=True,
        )
        after = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json=resolve_body,
        )

    assert before.status_code == 200
    assert before.json()["prefix_hits"][0]["reason"] == "warm cache"
    assert toggled["zdr"] is True
    assert after.status_code == 200
    assert after.json()["prefix_hits"][0]["reason"] == "warm cache"


def test_resolve_applies_the_conversation_lookback_to_prefix_entries() -> None:
    # Prefix freshness is stamped from received_at (the provider cache clock).
    # Entries past the ~5-minute warmth window still resolve — the runtime
    # downgrades them to conversation-identity-only — but entries past the
    # conversation lookback are never served.
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.stale",
            subject="sup_ingest_stale",
            email="ingest-stale@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        payload = _ingest_payload(
            organization_id=organization_id, router_id=router["id"]
        )
        stale = (datetime.now(tz=UTC) - timedelta(minutes=10)).isoformat()
        payload["received_at"] = stale
        payload["completed_at"] = stale

        ingested = client.post(
            "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
        )
        resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "prefix_hashes": [PREFIX_HASH],
            },
        )

        beyond_lookback = (datetime.now(tz=UTC) - timedelta(minutes=40)).isoformat()
        expired_payload = _ingest_payload(
            organization_id=organization_id,
            router_id=router["id"],
            request_id="chatcmpl-ingest-expired",
        )
        expired_payload["received_at"] = beyond_lookback
        expired_payload["completed_at"] = beyond_lookback
        expired_payload["prefix_entry"]["prefix_hash"] = "9" * 64
        expired_ingested = client.post(
            "/internal/routing/requests", headers=INTERNAL_HEADERS, json=expired_payload
        )
        expired_resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "prefix_hashes": ["9" * 64],
            },
        )

    assert ingested.status_code == 202
    assert resolved.status_code == 200
    hits = resolved.json()["prefix_hits"]
    assert len(hits) == 1
    assert hits[0]["hash"] == PREFIX_HASH
    assert expired_ingested.status_code == 202
    assert expired_resolved.status_code == 200
    assert expired_resolved.json()["prefix_hits"] == []


def test_ingest_rejects_naive_received_at() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.naive",
            subject="sup_ingest_naive",
            email="ingest-naive@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        payload = _ingest_payload(
            organization_id=organization_id, router_id=router["id"]
        )
        payload["received_at"] = "2026-06-10T12:00:00"  # no UTC offset

        response = client.post(
            "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
        )

    assert response.status_code == 422


def test_ingest_rejects_mismatched_org_router_pairing() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token_a, org_a = _bootstrap_org(
            client,
            token="header.ingest.org-a",
            subject="sup_ingest_org_a",
            email="ingest-org-a@example.test",
        )
        _token_b, org_b = _bootstrap_org(
            client,
            token="header.ingest.org-b",
            subject="sup_ingest_org_b",
            email="ingest-org-b@example.test",
        )
        router_a = _create_router(client, token=token_a, organization_id=org_a)

        mismatched = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=_ingest_payload(organization_id=org_b, router_id=router_a["id"]),
        )
        unknown_router = client.post(
            "/internal/routing/requests",
            headers=INTERNAL_HEADERS,
            json=_ingest_payload(organization_id=org_a, router_id="rtr_missing"),
        )

    assert mismatched.status_code == 400
    assert unknown_router.status_code == 400


def test_prefix_state_endpoint_applies_entry_and_resolves_by_either_tier() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.prefixstate",
            subject="sup_ingest_prefixstate",
            email="ingest-prefixstate@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        entry = _ingest_payload(
            organization_id=organization_id, router_id=router["id"]
        )["prefix_entry"]
        entry["loose_prefix_hash"] = "b" * 64

        missing_token = client.post(
            "/internal/routing/prefix-entries",
            json={
                "organization_id": organization_id,
                "router_id": router["id"],
                "received_at": datetime.now(tz=UTC).isoformat(),
                "zdr": False,
                "prefix_entry": entry,
            },
        )
        assert missing_token.status_code == 401

        applied = client.post(
            "/internal/routing/prefix-entries",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": organization_id,
                "router_id": router["id"],
                "received_at": datetime.now(tz=UTC).isoformat(),
                "zdr": False,
                "prefix_entry": entry,
            },
        )
        assert applied.status_code == 202
        assert applied.json() == {"applied": True}

        for lookup_hash in (PREFIX_HASH, "b" * 64):
            resolved = client.post(
                f"/internal/routing/routers/{router['id']}/resolve",
                headers=INTERNAL_HEADERS,
                json={
                    "api_key": router["_routing_api_key"],
                    "prefix_hashes": [lookup_hash],
                },
            )
            assert resolved.status_code == 200
            hits = resolved.json()["prefix_hits"]
            assert len(hits) == 1
            assert hits[0]["hash"] == PREFIX_HASH
            assert hits[0]["loose_hash"] == "b" * 64
            assert hits[0]["conversation_id"] == "c-123"

        cross_org = client.post(
            "/internal/routing/prefix-entries",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": "org_someone_else",
                "router_id": router["id"],
                "received_at": datetime.now(tz=UTC).isoformat(),
                "zdr": False,
                "prefix_entry": entry,
            },
        )
        assert cross_org.status_code == 400


def test_session_pin_lookup_upsert_and_router_scope() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.pins",
            subject="sup_ingest_pins",
            email="ingest-pins@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        lookup = {"router_id": router["id"], "pin_key": "sess_parent"}
        pin = {
            **lookup,
            "model": "openai/gpt-test",
            "reasoning_effort": "medium",
        }

        assert (
            client.post(
                "/internal/routing/session-pins/lookup", json=lookup
            ).status_code
            == 401
        )
        assert client.post(
            "/internal/routing/session-pins/lookup",
            headers=INTERNAL_HEADERS,
            json=lookup,
        ).json() == {"pin": None}

        applied = client.post(
            "/internal/routing/session-pins", headers=INTERNAL_HEADERS, json=pin
        )
        assert applied.status_code == 200
        assert applied.json() == {"applied": True}
        assert client.post(
            "/internal/routing/session-pins/lookup",
            headers=INTERNAL_HEADERS,
            json=lookup,
        ).json() == {"pin": {"model": "openai/gpt-test", "reasoning_effort": "medium"}}

        overwritten = client.post(
            "/internal/routing/session-pins",
            headers=INTERNAL_HEADERS,
            json={**pin, "model": "openai/gpt-other", "reasoning_effort": "high"},
        )
        assert overwritten.json() == {"applied": True}
        assert client.post(
            "/internal/routing/session-pins/lookup",
            headers=INTERNAL_HEADERS,
            json=lookup,
        ).json() == {"pin": {"model": "openai/gpt-other", "reasoning_effort": "high"}}

        unknown_router = client.post(
            "/internal/routing/session-pins",
            headers=INTERNAL_HEADERS,
            json={**pin, "router_id": "rtr_missing"},
        )
        assert unknown_router.status_code == 404
        oversized_key = client.post(
            "/internal/routing/session-pins/lookup",
            headers=INTERNAL_HEADERS,
            json={**lookup, "pin_key": "k" * 65},
        )
        assert oversized_key.status_code == 422

        resolve_url = f"/internal/routing/routers/{router['id']}/resolve"
        resolve_body = {"api_key": router["_routing_api_key"]}
        assert (
            client.post(
                resolve_url, headers=INTERNAL_HEADERS, json=resolve_body
            ).json()["session_pinning"]
            is False
        )
        assert (
            client.post(
                resolve_url, headers=INTERNAL_HEADERS, json=resolve_body
            ).json()["native_compaction"]
            is False
        )
        updated = client.put(
            f"/v1/organizations/{organization_id}/routers/{router['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Ingest Router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
                "session_pinning": True,
                "native_compaction": True,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["session_pinning"] is True
        assert updated.json()["native_compaction"] is True
        assert (
            client.post(
                resolve_url, headers=INTERNAL_HEADERS, json=resolve_body
            ).json()["session_pinning"]
            is True
        )
        assert (
            client.post(
                resolve_url, headers=INTERNAL_HEADERS, json=resolve_body
            ).json()["native_compaction"]
            is True
        )


def test_pending_lease_stamp_clear_and_auth() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.lease",
            subject="sup_ingest_lease",
            email="ingest-lease@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        payload = _ingest_payload(
            organization_id=organization_id, router_id=router["id"]
        )
        assert (
            client.post(
                "/internal/routing/requests", headers=INTERNAL_HEADERS, json=payload
            ).status_code
            == 202
        )

        unauthorized = client.post(
            "/internal/routing/prefix-entries/pending-lease",
            json={
                "router_id": router["id"],
                "conversation_id": "c-123",
                "decided_at_depth": 4,
                "pending_lease": None,
            },
        )
        assert unauthorized.status_code == 401

        stamped = client.post(
            "/internal/routing/prefix-entries/pending-lease",
            headers=INTERNAL_HEADERS,
            json={
                "router_id": router["id"],
                "conversation_id": "c-123",
                "decided_at_depth": 4,
                "pending_lease": {
                    "model": "openai/gpt-test",
                    "reasoning_effort": "medium",
                    "turns": 10,
                    "reason": "policy leased for 10 turns",
                },
            },
        )
        assert stamped.status_code == 200
        assert stamped.json() == {"updated_rows": 1}

        resolved = client.post(
            f"/internal/routing/routers/{router['id']}/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": router["_routing_api_key"],
                "prefix_hashes": [PREFIX_HASH],
            },
        )
        hit = resolved.json()["prefix_hits"][0]
        assert hit["pending_lease_model"] == "openai/gpt-test"
        assert hit["pending_lease_turns"] == 10

        # A stale write decided shallower than the clear is fenced out.
        cleared = client.post(
            "/internal/routing/prefix-entries/pending-lease",
            headers=INTERNAL_HEADERS,
            json={
                "router_id": router["id"],
                "conversation_id": "c-123",
                "decided_at_depth": 6,
                "pending_lease": None,
            },
        )
        assert cleared.json() == {"updated_rows": 1}
        stale = client.post(
            "/internal/routing/prefix-entries/pending-lease",
            headers=INTERNAL_HEADERS,
            json={
                "router_id": router["id"],
                "conversation_id": "c-123",
                "decided_at_depth": 4,
                "pending_lease": {
                    "model": "openai/stale",
                    "reasoning_effort": "medium",
                    "turns": 5,
                    "reason": None,
                },
            },
        )
        assert stale.json() == {"updated_rows": 0}


def test_router_lease_store_lookup_upsert_delete_and_prune() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.ingest.leases",
            subject="sup_ingest_leases",
            email="ingest-leases@example.test",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        key = {"router_id": router["id"], "lease_key": "speculation:conv-1"}
        expired_key = {"router_id": router["id"], "lease_key": "pending:conv-1"}
        now = datetime.now(tz=UTC)
        value = {
            "model": "openai/gpt-test",
            "reasoning_effort": "medium",
            "start_turn": 4,
            "turns_remaining": 3,
            "expires_at": (now + timedelta(minutes=30)).isoformat(),
        }

        def lookup(body: dict[str, Any]) -> dict[str, Any]:
            response = client.post(
                "/internal/routing/leases/lookup", headers=INTERNAL_HEADERS, json=body
            )
            assert response.status_code == 200
            return response.json()

        assert client.post("/internal/routing/leases/lookup", json=key).status_code == 401
        assert lookup(key) == {"lease": None}

        applied = client.post(
            "/internal/routing/leases", headers=INTERNAL_HEADERS, json={**key, **value}
        )
        assert applied.status_code == 200
        assert applied.json() == {"applied": True}
        stored = lookup(key)["lease"]
        assert stored["model"] == "openai/gpt-test"
        assert stored["reasoning_effort"] == "medium"
        assert stored["start_turn"] == 4
        assert stored["turns_remaining"] == 3
        assert datetime.fromisoformat(stored["expires_at"]) == datetime.fromisoformat(
            value["expires_at"]
        )

        client.post(
            "/internal/routing/leases",
            headers=INTERNAL_HEADERS,
            json={**key, **value, "model": "openai/gpt-other", "turns_remaining": 0},
        )
        overwritten = lookup(key)["lease"]
        assert overwritten["model"] == "openai/gpt-other"
        assert overwritten["turns_remaining"] == 0

        # An expired value reads as absent and is removed by prune; the
        # unexpired value survives.
        client.post(
            "/internal/routing/leases",
            headers=INTERNAL_HEADERS,
            json={
                **expired_key,
                **value,
                "expires_at": (now - timedelta(minutes=1)).isoformat(),
            },
        )
        assert lookup(expired_key) == {"lease": None}
        pruned = client.post(
            "/internal/routing/leases/prune",
            headers=INTERNAL_HEADERS,
            json={"router_id": router["id"]},
        )
        assert pruned.json() == {"pruned": 1}
        assert lookup(key)["lease"]["model"] == "openai/gpt-other"

        deleted = client.post(
            "/internal/routing/leases/delete", headers=INTERNAL_HEADERS, json=key
        )
        assert deleted.json() == {"applied": True}
        assert lookup(key) == {"lease": None}

        unknown_router = client.post(
            "/internal/routing/leases",
            headers=INTERNAL_HEADERS,
            json={**key, **value, "router_id": "rtr_missing"},
        )
        assert unknown_router.status_code == 404
        for invalid in (
            {**key, "lease_key": "k" * 513},
        ):
            assert (
                client.post(
                    "/internal/routing/leases/lookup", headers=INTERNAL_HEADERS, json=invalid
                ).status_code
                == 422
            )
        for invalid in (
            {**key, **value, "reasoning_effort": "extreme"},
            {**key, **value, "turns_remaining": -1},
            {**key, **value, "start_turn": -1},
        ):
            assert (
                client.post(
                    "/internal/routing/leases", headers=INTERNAL_HEADERS, json=invalid
                ).status_code
                == 422
            )
