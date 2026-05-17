from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.db import (
    Agent,
    Message,
    Session,
    SourceSnapshot,
    StorageBinding,
    Version,
    get_session,
    get_message,
    get_next_message_sequence_number,
    get_referencing_version_id_for_source_snapshot,
    list_expired_unreferenced_source_snapshots,
    lookup_agent_for_principal,
    lookup_session_for_principal,
    lookup_source_snapshot_for_principal,
    lookup_storage_binding_by_name_for_principal,
    lookup_storage_binding_for_principal,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    MessageStatus,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageBindingProvider,
    StorageProvider,
)


async def build_session() -> tuple[AsyncSession, AsyncEngine]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return session_factory(), engine


async def seed_agent_graph(session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    agent = Agent(
        id="agt_123",
        name="support-agent",
        organization_id="principal_123",
        active_version_id=None,
        created_at=now,
    )
    version = Version(
        id="ver_123",
        agent_id=agent.id,
        source_snapshot_id=None,
        manifest_json={"name": "support-agent", "entrypoint": "agent.py:agent"},
        source_bundle_key="source-bundles/ver_123.tar.gz",
        source_metadata=None,
        runtime_metadata_json={"language": "python"},
        created_at=now,
    )
    agent.active_version_id = version.id
    session_record = Session(
        id="sess_123",
        organization_id="principal_123",
        agent_id=agent.id,
        version_id=version.id,
        last_message_id=None,
        last_message_status=None,
        created_at=now,
    )

    other_agent = Agent(
        id="agt_other",
        name="other-agent",
        organization_id="principal_other",
        active_version_id=None,
        created_at=now,
    )
    other_version = Version(
        id="ver_other",
        agent_id=other_agent.id,
        source_snapshot_id=None,
        manifest_json={"name": "other-agent", "entrypoint": "agent.py:agent"},
        source_bundle_key="source-bundles/ver_other.tar.gz",
        source_metadata=None,
        runtime_metadata_json=None,
        created_at=now,
    )
    other_agent.active_version_id = other_version.id
    other_session = Session(
        id="sess_other",
        organization_id="principal_other",
        agent_id=other_agent.id,
        version_id=other_version.id,
        last_message_id=None,
        last_message_status=None,
        created_at=now,
    )

    session.add_all(
        [
            agent,
            version,
            session_record,
            other_agent,
            other_version,
            other_session,
        ]
    )
    await session.commit()


async def seed_message_rows(session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    session.add_all(
        [
            Message(
                id="msg_1",
                session_id="sess_123",
                sequence_number=1,
                parts=[{"type": "text", "text": "first"}],
                message_metadata=None,
                status=MessageStatus.QUEUED.value,
                attempt=1,
                output=None,
                created_at=now,
                completed_at=None,
            ),
            Message(
                id="msg_2",
                session_id="sess_123",
                sequence_number=2,
                parts=[{"type": "text", "text": "second"}],
                message_metadata={"ticket_id": "T-1"},
                status=MessageStatus.RUNNING.value,
                attempt=1,
                output=None,
                created_at=now,
                completed_at=None,
            ),
            Message(
                id="msg_other",
                session_id="sess_other",
                sequence_number=1,
                parts=[{"type": "text", "text": "other"}],
                message_metadata=None,
                status=MessageStatus.COMPLETED.value,
                attempt=1,
                output={"ok": True},
                created_at=now,
                completed_at=now,
            ),
        ]
    )
    await session.commit()


async def seed_source_snapshots(session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=10)

    owned_snapshot = SourceSnapshot(
        id="src_owned",
        organization_id="principal_123",
        status=SourceSnapshotStatus.READY,
        storage_provider=StorageProvider.GCS,
        bucket="dev-bucket",
        object_key="source-snapshots/src_owned/sha256-owned.tar.gz",
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=6,
        archive_sha256="a" * 64,
        origin=SourceSnapshotOrigin.LOCAL_CLI,
        created_at=now,
        verified_at=now,
    )
    other_snapshot = SourceSnapshot(
        id="src_other",
        organization_id="principal_other",
        status=SourceSnapshotStatus.READY,
        storage_provider=StorageProvider.GCS,
        bucket="dev-bucket",
        object_key="source-snapshots/src_other/sha256-other.tar.gz",
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=6,
        archive_sha256="b" * 64,
        origin=SourceSnapshotOrigin.LOCAL_CLI,
        created_at=now,
        verified_at=now,
    )
    expired_snapshot = SourceSnapshot(
        id="src_expired",
        organization_id="principal_123",
        status=SourceSnapshotStatus.FAILED,
        storage_provider=StorageProvider.GCS,
        bucket="dev-bucket",
        object_key="source-snapshots/src_expired/sha256-expired.tar.gz",
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=4,
        archive_sha256="c" * 64,
        origin=SourceSnapshotOrigin.CI,
        created_at=old,
        failure_reason="checksum mismatch",
    )
    referenced_snapshot = SourceSnapshot(
        id="src_referenced",
        organization_id="principal_123",
        status=SourceSnapshotStatus.FAILED,
        storage_provider=StorageProvider.GCS,
        bucket="dev-bucket",
        object_key="source-snapshots/src_referenced/sha256-referenced.tar.gz",
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=4,
        archive_sha256="d" * 64,
        origin=SourceSnapshotOrigin.CI,
        created_at=old,
        failure_reason="checksum mismatch",
    )
    fresh_snapshot = SourceSnapshot(
        id="src_fresh",
        organization_id="principal_123",
        status=SourceSnapshotStatus.FAILED,
        storage_provider=StorageProvider.GCS,
        bucket="dev-bucket",
        object_key="source-snapshots/src_fresh/sha256-fresh.tar.gz",
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=4,
        archive_sha256="e" * 64,
        origin=SourceSnapshotOrigin.CI,
        created_at=now,
        failure_reason="checksum mismatch",
    )
    referencing_version = Version(
        id="ver_ref",
        agent_id="agt_123",
        source_snapshot_id="src_referenced",
        manifest_json={"name": "support-agent", "entrypoint": "agent.py:agent"},
        source_bundle_key="source-bundles/ver_ref.tar.gz",
        source_metadata={"source_snapshot_id": "src_referenced"},
        runtime_metadata_json=None,
        created_at=now,
    )

    session.add_all(
        [
            owned_snapshot,
            other_snapshot,
            expired_snapshot,
            referenced_snapshot,
            fresh_snapshot,
            referencing_version,
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_lookup_agent_for_principal_distinguishes_access_outcomes() -> None:
    session, engine = await build_session()
    await seed_agent_graph(session)

    owned = await lookup_agent_for_principal(
        session,
        agent_id="agt_123",
        principal_id="principal_123",
    )
    inaccessible = await lookup_agent_for_principal(
        session,
        agent_id="agt_123",
        principal_id="principal_other",
    )
    missing = await lookup_agent_for_principal(
        session,
        agent_id="agt_missing",
        principal_id="principal_123",
    )

    assert owned.record is not None
    assert owned.record.id == "agt_123"
    assert owned.exists is True
    assert inaccessible.record is None
    assert inaccessible.exists is True
    assert missing.record is None
    assert missing.exists is False

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_lookup_session_for_principal_distinguishes_access_outcomes() -> None:
    session, engine = await build_session()
    await seed_agent_graph(session)

    owned = await lookup_session_for_principal(
        session,
        session_id="sess_123",
        principal_id="principal_123",
        lock_for_update=True,
    )
    inaccessible = await lookup_session_for_principal(
        session,
        session_id="sess_123",
        principal_id="principal_other",
    )
    missing = await lookup_session_for_principal(
        session,
        session_id="sess_missing",
        principal_id="principal_123",
    )

    assert owned.record is not None
    assert owned.record.id == "sess_123"
    assert owned.exists is True
    assert inaccessible.record is None
    assert inaccessible.exists is True
    assert missing.record is None
    assert missing.exists is False

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_message_query_helpers_scope_messages_and_sequence_numbers() -> None:
    session, engine = await build_session()
    await seed_agent_graph(session)
    await seed_message_rows(session)

    next_primary = await get_next_message_sequence_number(
        session,
        session_id="sess_123",
    )
    next_other = await get_next_message_sequence_number(
        session,
        session_id="sess_other",
    )
    owned_message = await get_message(
        session,
        session_id="sess_123",
        message_id="msg_2",
        lock_for_update=True,
    )
    cross_session_message = await get_message(
        session,
        session_id="sess_other",
        message_id="msg_2",
    )

    assert next_primary == 3
    assert next_other == 2
    assert owned_message is not None
    assert owned_message.sequence_number == 2
    assert cross_session_message is None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_session_and_storage_binding_lookup_edges() -> None:
    session, engine = await build_session()
    await seed_agent_graph(session)
    storage_binding = StorageBinding(
        id="sb_123",
        organization_id="principal_123",
        provider=StorageBindingProvider.GCS,
        name="customer-data",
        bucket="bucket",
        base_prefix="snapshots",
        service_account_key_credential_name="GCS_SERVICE_ACCOUNT",
        created_by_user_id="usr_123",
        updated_by_user_id="usr_123",
    )
    other_binding = StorageBinding(
        id="sb_other",
        organization_id="principal_other",
        provider=StorageBindingProvider.GCS,
        name="other-data",
        bucket="bucket",
        base_prefix="snapshots",
        service_account_key_credential_name="GCS_SERVICE_ACCOUNT",
        created_by_user_id="usr_other",
        updated_by_user_id="usr_other",
    )
    session.add_all([storage_binding, other_binding])
    await session.commit()

    assert await get_session(session, session_id="sess_missing") is None

    missing_by_name = await lookup_storage_binding_by_name_for_principal(
        session,
        organization_id="principal_123",
        name="missing",
        principal_id="principal_123",
    )
    inaccessible_by_name = await lookup_storage_binding_by_name_for_principal(
        session,
        organization_id="principal_other",
        name="other-data",
        principal_id="principal_123",
    )
    owned_by_name = await lookup_storage_binding_by_name_for_principal(
        session,
        organization_id="principal_123",
        name="customer-data",
        principal_id="principal_123",
    )

    missing_by_id = await lookup_storage_binding_for_principal(
        session,
        storage_binding_id="sb_missing",
        principal_id="principal_123",
    )
    inaccessible_by_id = await lookup_storage_binding_for_principal(
        session,
        storage_binding_id="sb_other",
        principal_id="principal_123",
    )
    owned_by_id = await lookup_storage_binding_for_principal(
        session,
        storage_binding_id="sb_123",
        principal_id="principal_123",
    )

    assert missing_by_name.exists is False
    assert inaccessible_by_name.exists is True and inaccessible_by_name.record is None
    assert owned_by_name.record is storage_binding
    assert missing_by_id.exists is False
    assert inaccessible_by_id.exists is True and inaccessible_by_id.record is None
    assert owned_by_id.record is storage_binding

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_source_snapshot_query_helpers_filter_expired_and_find_references() -> (
    None
):
    session, engine = await build_session()
    await seed_agent_graph(session)
    await seed_source_snapshots(session)

    owned = await lookup_source_snapshot_for_principal(
        session,
        source_snapshot_id="src_owned",
        principal_id="principal_123",
    )
    inaccessible = await lookup_source_snapshot_for_principal(
        session,
        source_snapshot_id="src_other",
        principal_id="principal_123",
    )
    missing = await lookup_source_snapshot_for_principal(
        session,
        source_snapshot_id="src_missing",
        principal_id="principal_123",
    )
    expired = await list_expired_unreferenced_source_snapshots(
        session,
        older_than=datetime.now(timezone.utc) - timedelta(days=7),
    )
    referenced_version_id = await get_referencing_version_id_for_source_snapshot(
        session,
        source_snapshot_id="src_referenced",
    )

    assert owned.record is not None
    assert owned.record.id == "src_owned"
    assert owned.exists is True
    assert inaccessible.record is None
    assert inaccessible.exists is True
    assert missing.record is None
    assert missing.exists is False
    assert [snapshot.id for snapshot in expired] == ["src_expired"]
    assert referenced_version_id == "ver_ref"

    await session.close()
    await engine.dispose()
