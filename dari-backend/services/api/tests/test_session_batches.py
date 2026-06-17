from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from agent_host.db import Message, Session as SessionRecord, SessionBatchItem
from agent_host.domain import MessageStatus

from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
)

_MANIFEST_SANDBOX = {"provider": "e2b", "provider_api_key_secret": "E2B_API_KEY"}


def test_session_metadata_persists_and_filters_sessions() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]

        matching = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers("test-api-key"),
            json={
                "metadata": {
                    "managed_run_id": "run_123",
                    "kind": "tester",
                    "task_index": "1",
                    "llm_id": "medium-claude",
                }
            },
        )
        other = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers("test-api-key"),
            json={"metadata": {"managed_run_id": "run_other"}},
        )
        response = client.get(
            "/v1/sessions?metadata.managed_run_id=run_123",
            headers=_auth_headers("test-api-key"),
        )

    assert matching.status_code == 201
    assert matching.json()["metadata"]["managed_run_id"] == "run_123"
    assert other.status_code == 201
    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert [session["id"] for session in sessions] == [matching.json()["id"]]
    assert sessions[0]["metadata"]["kind"] == "tester"


def test_session_metadata_validation_rejects_invalid_keys() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        response = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers=_auth_headers("test-api-key"),
            json={"metadata": {"bad key": "value"}},
        )

    assert response.status_code == 422


def test_create_session_batch_creates_sessions_preserves_order_and_is_idempotent() -> (
    None
):
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        version_id = created.json()["version_id"]
        payload = {
            "idempotency_key": "docs-run-123",
            "items": [
                _batch_item(agent_id, version_id, task_index="0", llm_id="fast"),
                _batch_item(agent_id, version_id, task_index="1", llm_id="medium"),
                _batch_item(agent_id, version_id, task_index="2", llm_id="slow"),
            ],
        }

        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json=payload,
        )
        replay = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json=payload,
        )
        batch_payload = response.json()
        batch_state = client.get(
            f"/v1/session-batches/{batch_payload['batch_id']}",
            headers=_auth_headers("test-api-key"),
        )
        db_counts = asyncio.run(
            _count_batch_records(client.app, batch_payload["batch_id"])
        )

    assert response.status_code == 201
    assert replay.status_code == 201
    assert replay.json()["batch_id"] == batch_payload["batch_id"]
    assert [item["session_id"] for item in replay.json()["sessions"]] == [
        item["session_id"] for item in batch_payload["sessions"]
    ]
    assert [item["index"] for item in batch_payload["sessions"]] == [0, 1, 2]
    assert [item["metadata"]["task_index"] for item in batch_payload["sessions"]] == [
        "0",
        "1",
        "2",
    ]
    assert all(
        item["session_id"].startswith("sess_") for item in batch_payload["sessions"]
    )
    assert db_counts == (3, 3)
    assert batch_state.status_code == 200
    assert sum(batch_state.json()["counts"].values()) == 3


def test_create_session_batch_rejects_multiple_agents() -> None:
    with build_test_client() as client:
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item("agt_one", "ver_one"),
                    _batch_item("agt_two", "ver_two", task_index="1"),
                ]
            },
        )

    assert response.status_code == 422
    assert "same agent_id" in response.text


def test_session_batch_get_uses_empty_session_metadata_over_item_metadata() -> None:
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        agent_id = created.json()["id"]
        version_id = created.json()["version_id"]
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item(agent_id, version_id, task_index="0"),
                ]
            },
        )
        batch_payload = response.json()
        session_id = batch_payload["sessions"][0]["session_id"]
        asyncio.run(_set_session_metadata(client.app, session_id, {}))
        batch_state = client.get(
            f"/v1/session-batches/{batch_payload['batch_id']}",
            headers=_auth_headers("test-api-key"),
        )

    assert response.status_code == 201
    assert batch_state.status_code == 200
    assert batch_state.json()["sessions"][0]["metadata"] == {}


def test_session_batch_get_aggregates_completed_and_failed_sessions() -> None:
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        agent_id = created.json()["id"]
        version_id = created.json()["version_id"]
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item(agent_id, version_id, task_index="0", llm_id="fast"),
                    _batch_item(agent_id, version_id, task_index="1", llm_id="slow"),
                ]
            },
        )
        batch_id = response.json()["batch_id"]
        session_ids = [item["session_id"] for item in response.json()["sessions"]]
        asyncio.run(
            _mark_last_messages(
                client.app,
                {
                    session_ids[0]: MessageStatus.COMPLETED.value,
                    session_ids[1]: MessageStatus.FAILED.value,
                },
            )
        )
        state = client.get(
            f"/v1/session-batches/{batch_id}",
            headers=_auth_headers("test-api-key"),
        )

    assert state.status_code == 200
    assert state.json()["status"] == "partial_failed"
    assert state.json()["counts"] == {
        "queued": 0,
        "running": 0,
        "completed": 1,
        "failed": 1,
    }
    assert [item["status"] for item in state.json()["sessions"]] == [
        "completed",
        "failed",
    ]


def test_session_batch_partial_failure_records_per_item_error() -> None:
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item(created.json()["id"], created.json()["version_id"]),
                    _batch_item(created.json()["id"], "ver_missing", task_index="1"),
                ]
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["status"] == "partial_failed"
    assert payload["sessions"][0]["status"] == "queued"
    assert payload["sessions"][1]["status"] == "failed"
    assert payload["sessions"][1]["error"]


def test_session_batch_all_failed_creation_emits_batch_failed_webhook() -> None:
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        dispatcher = CapturingWebhookDispatcher()
        client.app.state.agent_webhook_service._dispatcher = dispatcher
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        configured = client.put(
            f"/v1/agents/{agent_id}/webhook",
            headers=_auth_headers("test-api-key"),
            json={
                "webhook_url": "https://example.com/dari/webhook",
                "event_types": ["batch.failed"],
            },
        )
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item(agent_id, "ver_missing", task_index="0"),
                ]
            },
        )

    assert configured.status_code == 200
    assert response.status_code == 201
    payload = response.json()
    assert payload["status"] == "failed"
    assert payload["sessions"][0]["session_id"] is None
    assert payload["sessions"][0]["version_id"] == "ver_missing"
    assert payload["sessions"][0]["status"] == "failed"
    assert len(dispatcher.posts) == 1
    webhook_payload = dispatcher.posts[0]["payload"]
    assert webhook_payload["type"] == "batch.failed"
    assert webhook_payload["data"]["batch_id"] == payload["batch_id"]
    assert webhook_payload["data"]["status"] == "failed"
    assert webhook_payload["data"]["counts"] == {
        "queued": 0,
        "running": 0,
        "completed": 0,
        "failed": 1,
    }


def test_session_batch_authorization_is_scoped_to_organization() -> None:
    archive_bytes = _build_batch_archive()

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("test-api-key"),
            json={"name": "support-agent", "source_snapshot_id": source_snapshot_id},
        )
        response = client.post(
            "/v1/session-batches",
            headers=_auth_headers("test-api-key"),
            json={
                "items": [
                    _batch_item(created.json()["id"], created.json()["version_id"])
                ]
            },
        )
        forbidden = client.get(
            f"/v1/session-batches/{response.json()['batch_id']}",
            headers=_auth_headers("other-api-key"),
        )

    assert forbidden.status_code == 403


class CapturingWebhookDispatcher:
    def __init__(self) -> None:
        self.posts: list[dict[str, object]] = []
        self.validated_urls: list[str] = []

    async def validate_url(self, webhook_url: str) -> None:
        self.validated_urls.append(webhook_url)

    async def post_json(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None:
        self.posts.append(
            {
                "webhook_url": webhook_url,
                "payload": payload,
                "signing_secret": signing_secret,
            }
        )


def _build_batch_archive() -> bytes:
    return build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        llm={
            "default": "medium-claude",
            "options": {
                "fast": {"provider": "baseten", "model": "deepseek-ai/DeepSeek-V4-Pro"},
                "medium": {
                    "provider": "baseten",
                    "model": "deepseek-ai/DeepSeek-V4-Pro",
                },
                "slow": {"provider": "baseten", "model": "deepseek-ai/DeepSeek-V4-Pro"},
                "medium-claude": {
                    "provider": "anthropic",
                    "model": "claude-sonnet-4-5",
                },
            },
        },
    )


def _batch_item(
    agent_id: str,
    version_id: str,
    *,
    task_index: str = "0",
    llm_id: str = "medium-claude",
) -> dict[str, object]:
    return {
        "agent_id": agent_id,
        "version_id": version_id,
        "llm_id": llm_id,
        "metadata": {
            "managed_run_id": "run_123",
            "kind": "tester",
            "task_index": task_index,
            "llm_id": llm_id,
        },
        "message": {
            "content": [{"type": "text", "text": f"Run tester {task_index}"}],
        },
    }


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _count_batch_records(app, batch_id: str) -> tuple[int, int]:
    async with app.state.db_session_factory() as session:
        session_count = await session.scalar(select(func.count(SessionRecord.id)))
        item_count = await session.scalar(
            select(func.count(SessionBatchItem.id)).where(
                SessionBatchItem.batch_id == batch_id
            )
        )
    return int(session_count or 0), int(item_count or 0)


async def _set_session_metadata(app, session_id: str, metadata: dict[str, str]) -> None:
    async with app.state.db_session_factory() as session:
        session_record = await session.get(SessionRecord, session_id)
        assert session_record is not None
        session_record.metadata_json = metadata
        await session.commit()


async def _mark_last_messages(app, statuses: dict[str, str]) -> None:
    async with app.state.db_session_factory() as session:
        for session_id, status in statuses.items():
            session_record = await session.get(SessionRecord, session_id)
            assert session_record is not None
            assert session_record.last_message_id is not None
            message = await session.get(Message, session_record.last_message_id)
            assert message is not None
            message.status = status
            session_record.last_message_status = status
        await session.commit()
