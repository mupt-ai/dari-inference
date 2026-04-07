from __future__ import annotations

import io

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import FileService, FileTooLargeError
from agent_host.db import File, metadata
from agent_host.execution import InMemoryObjectStore


async def build_session() -> tuple[AsyncSession, AsyncEngine, InMemoryObjectStore]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    session = session_factory()
    store = InMemoryObjectStore()
    return session, engine, store


@pytest.mark.asyncio
async def test_upload_file_persists_metadata_and_blob() -> None:
    session, engine, store = await build_session()
    service = FileService(
        bucket="test-files",
        object_store=store,
        max_size_bytes=50 * 1024 * 1024,
    )

    created = await service.upload_file(
        session,
        filename="../ticket.txt",
        content_type=" text/plain ",
        fileobj=io.BytesIO(b"hello world"),
        size_bytes=11,
        principal_id="principal_123",
    )
    record = await session.get(File, created.id)
    object_metadata = await store.get_object_metadata(
        bucket="test-files",
        object_key="files/" + created.id,
    )
    stored_bytes = b"".join(
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="test-files",
                object_key="files/" + created.id,
            )
        ]
    )

    assert created.id.startswith("file_")
    assert created.filename == "ticket.txt"
    assert created.size_bytes == 11
    assert record is not None
    assert record.filename == "ticket.txt"
    assert record.size_bytes == 11
    assert record.content_type == "text/plain"
    assert record.bucket == "test-files"
    assert record.storage_key == f"files/{created.id}"
    assert record.created_by_principal_id == "principal_123"
    assert object_metadata is not None
    assert object_metadata.size_bytes == 11
    assert stored_bytes == b"hello world"

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_upload_file_rejects_empty_filename() -> None:
    session, engine, store = await build_session()
    service = FileService(
        bucket="test-files",
        object_store=store,
        max_size_bytes=50 * 1024 * 1024,
    )

    with pytest.raises(ValueError, match="filename must be provided"):
        await service.upload_file(
            session,
            filename="   ",
            content_type="text/plain",
            fileobj=io.BytesIO(b"hello world"),
            size_bytes=11,
            principal_id="principal_123",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_upload_file_rejects_payload_over_size_limit() -> None:
    session, engine, store = await build_session()
    service = FileService(bucket="test-files", object_store=store, max_size_bytes=5)

    with pytest.raises(FileTooLargeError, match="maximum allowed size"):
        await service.upload_file(
            session,
            filename="ticket.txt",
            content_type="text/plain",
            fileobj=io.BytesIO(b"hello world"),
            size_bytes=11,
            principal_id="principal_123",
        )

    assert store._objects == {}

    await session.close()
    await engine.dispose()
