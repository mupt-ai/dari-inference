from __future__ import annotations

import io
import tarfile
from types import SimpleNamespace

import pytest

from agent_host.application.starter_agents import (
    STARTER_AGENT_NAME,
    STARTER_AGENT_PUBLISH_STATUS_FAILED,
    STARTER_AGENT_PUBLISH_STATUS_PUBLISHING,
    STARTER_AGENT_PUBLISH_STATUS_READY,
    StarterAgentNotFoundError,
    _build_hello_flue_archive_bytes,
    _truncate_failure_reason,
    ensure_hello_flue_starter_agent,
    mark_hello_flue_starter_agent_publish_failed,
    publish_hello_flue_starter_agent,
)


class FakeSession:
    def __init__(self, record: object | None = None) -> None:
        self.record = record
        self.added: list[object] = []
        self.commits = 0

    async def get(self, model: object, record_id: str) -> object | None:
        return self.record

    def add(self, record: object) -> None:
        self.added.append(record)

    async def commit(self) -> None:
        self.commits += 1


class FakePublishingService:
    def __init__(self, agents: list[object], created: object | None = None) -> None:
        self.agents = agents
        self.created = created
        self.publish_requests: list[object] = []

    async def list_agents(self, session: object, *, principal_id: str) -> list[object]:
        return self.agents

    async def publish_agent_version(
        self,
        session: object,
        request: object,
        *,
        principal_id: str,
        user_id: str,
    ) -> object:
        self.publish_requests.append((request, principal_id, user_id))
        return self.created


def test_hello_flue_starter_archive_declares_openrouter_secret() -> None:
    archive_bytes = io.BytesIO(_build_hello_flue_archive_bytes())
    members: dict[str, str] = {}
    with tarfile.open(fileobj=archive_bytes, mode="r:gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            extracted = archive.extractfile(member)
            assert extracted is not None
            members[member.name] = extracted.read().decode("utf-8")

    expected_manifest = (
        "name: hello-flue\nsandbox:\n  secrets:\n    - OPENROUTER_API_KEY\n"
    )
    assert members["dari.yml"] == expected_manifest
    assert "harness:" not in members["dari.yml"]
    assert "flue:" not in members["dari.yml"]
    assert "routing:" not in members["dari.yml"]
    assert "package.json" in members
    assert "agents/hello-flue.ts" in members


def test_hello_flue_starter_archive_uses_deterministic_gzip_mtime() -> None:
    archive_bytes = _build_hello_flue_archive_bytes()

    assert int.from_bytes(archive_bytes[4:8], "little") == 0


class FakeSnapshotService:
    def __init__(self) -> None:
        self.ingest_requests: list[object] = []

    async def ingest_source_snapshot(
        self,
        session: object,
        request: object,
        *,
        archive_bytes: bytes,
        principal_id: str,
    ) -> object:
        self.ingest_requests.append((request, archive_bytes, principal_id))
        return SimpleNamespace(source_snapshot_id="snap_123")


@pytest.mark.asyncio
async def test_ensure_starter_agent_returns_existing_ready_agent() -> None:
    agent = SimpleNamespace(
        id="agt_existing",
        name=STARTER_AGENT_NAME,
        active_version_id="ver_123",
        publish_status=STARTER_AGENT_PUBLISH_STATUS_READY,
    )
    session = FakeSession()

    publication = await ensure_hello_flue_starter_agent(
        session,
        organization_id="org_123",
        publishing_service=FakePublishingService([agent]),
    )

    assert publication.agent_id == "agt_existing"
    assert publication.version_id == "ver_123"
    assert publication.publish_status == STARTER_AGENT_PUBLISH_STATUS_READY
    assert session.commits == 0


@pytest.mark.asyncio
async def test_ensure_starter_agent_marks_unpublished_existing_agent_publishing() -> (
    None
):
    listed = SimpleNamespace(
        id="agt_existing",
        name=STARTER_AGENT_NAME,
        active_version_id=None,
        publish_status=STARTER_AGENT_PUBLISH_STATUS_FAILED,
    )
    record = SimpleNamespace(
        publish_status=STARTER_AGENT_PUBLISH_STATUS_FAILED,
        publish_failure_reason="old failure",
    )
    session = FakeSession(record=record)

    publication = await ensure_hello_flue_starter_agent(
        session,
        organization_id="org_123",
        publishing_service=FakePublishingService([listed]),
    )

    assert publication.agent_id == "agt_existing"
    assert publication.publish_status == STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
    assert record.publish_status == STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
    assert record.publish_failure_reason is None
    assert session.commits == 1


@pytest.mark.asyncio
async def test_ensure_starter_agent_creates_shell_when_missing() -> None:
    session = FakeSession()

    publication = await ensure_hello_flue_starter_agent(
        session,
        organization_id="org_123",
        publishing_service=FakePublishingService(
            [SimpleNamespace(id="agt_other", name="other")]
        ),
    )

    assert publication.agent_id.startswith("agt_")
    assert publication.publish_status == STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
    assert session.added[0].name == STARTER_AGENT_NAME
    assert session.added[0].organization_id == "org_123"
    assert session.commits == 1


@pytest.mark.asyncio
async def test_publish_starter_agent_rejects_unknown_agent() -> None:
    with pytest.raises(StarterAgentNotFoundError, match="Unknown starter agent"):
        await publish_hello_flue_starter_agent(
            FakeSession(),
            agent_id="agt_missing",
            organization_id="org_123",
            user_id="usr_123",
            source_snapshot_service=FakeSnapshotService(),
            publishing_service=FakePublishingService([]),
        )


@pytest.mark.asyncio
async def test_publish_starter_agent_returns_existing_active_version() -> None:
    listed = SimpleNamespace(
        id="agt_existing",
        name=STARTER_AGENT_NAME,
        active_version_id="ver_existing",
    )
    record = SimpleNamespace(
        publish_status=STARTER_AGENT_PUBLISH_STATUS_FAILED,
        publish_failure_reason="failed",
    )
    session = FakeSession(record=record)

    publication = await publish_hello_flue_starter_agent(
        session,
        agent_id="agt_existing",
        organization_id="org_123",
        user_id="usr_123",
        source_snapshot_service=FakeSnapshotService(),
        publishing_service=FakePublishingService([listed]),
    )

    assert publication.active_version_id == "ver_existing"
    assert record.publish_status == STARTER_AGENT_PUBLISH_STATUS_READY
    assert record.publish_failure_reason is None
    assert session.commits == 1


@pytest.mark.asyncio
async def test_publish_starter_agent_ingests_archive_and_publishes_version() -> None:
    listed = SimpleNamespace(
        id="agt_existing", name=STARTER_AGENT_NAME, active_version_id=None
    )
    record = SimpleNamespace(publish_status=STARTER_AGENT_PUBLISH_STATUS_PUBLISHING)
    session = FakeSession(record=record)
    snapshot_service = FakeSnapshotService()
    publishing_service = FakePublishingService(
        [listed],
        created=SimpleNamespace(agent_id="agt_existing", version_id="ver_new"),
    )

    publication = await publish_hello_flue_starter_agent(
        session,
        agent_id="agt_existing",
        organization_id="org_123",
        user_id="usr_123",
        source_snapshot_service=snapshot_service,
        publishing_service=publishing_service,
    )

    snapshot_request, archive_bytes, principal_id = snapshot_service.ingest_requests[0]
    publish_request, publish_principal_id, publish_user_id = (
        publishing_service.publish_requests[0]
    )
    assert publication.version_id == "ver_new"
    assert snapshot_request.metadata["example"] == STARTER_AGENT_NAME
    assert archive_bytes == _build_hello_flue_archive_bytes()
    assert principal_id == "org_123"
    assert publish_request.source_snapshot_id == "snap_123"
    assert (publish_principal_id, publish_user_id) == ("org_123", "usr_123")
    assert record.publish_status == STARTER_AGENT_PUBLISH_STATUS_READY
    assert record.publish_failure_reason is None
    assert session.commits == 1


@pytest.mark.asyncio
async def test_mark_starter_agent_publish_failed_handles_terminal_states() -> None:
    missing_session = FakeSession(record=None)
    await mark_hello_flue_starter_agent_publish_failed(
        missing_session,
        agent_id="agt_missing",
        organization_id="org_123",
        failure_reason="failed",
    )
    assert missing_session.commits == 0

    other_org = SimpleNamespace(organization_id="other", active_version_id=None)
    other_session = FakeSession(record=other_org)
    await mark_hello_flue_starter_agent_publish_failed(
        other_session,
        agent_id="agt_123",
        organization_id="org_123",
        failure_reason="failed",
    )
    assert other_session.commits == 0

    active = SimpleNamespace(
        organization_id="org_123",
        active_version_id="ver_123",
        publish_status=STARTER_AGENT_PUBLISH_STATUS_FAILED,
        publish_failure_reason="old",
    )
    active_session = FakeSession(record=active)
    await mark_hello_flue_starter_agent_publish_failed(
        active_session,
        agent_id="agt_123",
        organization_id="org_123",
        failure_reason="failed",
    )
    assert active.publish_status == STARTER_AGENT_PUBLISH_STATUS_READY
    assert active.publish_failure_reason is None

    inactive = SimpleNamespace(
        organization_id="org_123",
        active_version_id=None,
        publish_status=STARTER_AGENT_PUBLISH_STATUS_PUBLISHING,
        publish_failure_reason=None,
    )
    inactive_session = FakeSession(record=inactive)
    await mark_hello_flue_starter_agent_publish_failed(
        inactive_session,
        agent_id="agt_123",
        organization_id="org_123",
        failure_reason="  very   bad  ",
    )
    assert inactive.publish_status == STARTER_AGENT_PUBLISH_STATUS_FAILED
    assert inactive.publish_failure_reason == "very bad"


def test_truncate_failure_reason_defaults_and_truncates() -> None:
    assert _truncate_failure_reason(" \n ") == "Starter agent deployment failed."
    assert _truncate_failure_reason("x" * 1000) == "x" * 1000
    assert _truncate_failure_reason("x" * 1001) == f"{'x' * 997}..."
