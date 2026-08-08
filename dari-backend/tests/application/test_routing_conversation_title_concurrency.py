from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agent_host.application import (
    RoutingConversationTitleClaim,
    RoutingConversationTitleService,
)
from agent_host.contracts import RoutingConversationTitleClaimPayload
from agent_host.db import (
    ModelRouter,
    Organization,
    RoutingConversationTitleState,
    RoutingRequest,
    User,
    metadata,
)


@dataclass(frozen=True, slots=True)
class _ConcurrencyContext:
    session_factory: async_sessionmaker[AsyncSession]
    suffix: str
    user_id: str
    organization_id: str
    router_id: str

    def claim_payload(
        self,
        *,
        conversation_id: str,
        request_id: str,
    ) -> RoutingConversationTitleClaimPayload:
        return RoutingConversationTitleClaimPayload(
            organization_id=self.organization_id,
            router_id=self.router_id,
            api_key_id=None,
            attributed_user_id=None,
            source_protocol="anthropic_messages",
            conversation_id=conversation_id,
            request_id=request_id,
            zdr=False,
            trigger="initial_candidate",
            observed_user_turn_count=1,
        )


def _postgres_test_url() -> str | None:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    host = os.environ.get("DATABASE_HOST")
    name = os.environ.get("DATABASE_NAME")
    user = os.environ.get("DATABASE_USER")
    password = os.environ.get("DATABASE_PASSWORD")
    if not (host and name and user and password):
        return None
    port = os.environ.get("DATABASE_PORT", "5432")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{name}"


async def _create_schema_if_empty(engine: AsyncEngine) -> bool:
    async with engine.begin() as connection:
        schema_was_empty = not await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).has_table("users")
        )
        if schema_was_empty:
            await connection.run_sync(metadata.create_all)
    return schema_was_empty


async def _drop_test_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(metadata.drop_all)


@pytest.fixture
async def concurrency_context() -> AsyncIterator[_ConcurrencyContext]:
    database_url = _postgres_test_url()
    if database_url is None:
        pytest.skip("PostgreSQL is required for title-claim concurrency coverage")

    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex
    context = _ConcurrencyContext(
        session_factory=session_factory,
        suffix=suffix,
        user_id=f"usr_title_race_{suffix}",
        organization_id=f"org_title_race_{suffix}",
        router_id=f"rtr_title_race_{suffix}",
    )
    schema_was_empty = False
    try:
        schema_was_empty = await _create_schema_if_empty(engine)
        async with session_factory() as session:
            session.add(
                User(
                    id=context.user_id,
                    supabase_user_id=f"sup_title_race_{suffix}",
                    email=f"title-race-{suffix}@example.test",
                    display_name="Title Race User",
                )
            )
            await session.flush()
            session.add(
                Organization(
                    id=context.organization_id,
                    name="Title Race Organization",
                    slug=f"title-race-{suffix}",
                    created_by_user_id=context.user_id,
                    personal_owner_user_id=None,
                )
            )
            await session.flush()
            session.add(
                ModelRouter(
                    id=context.router_id,
                    organization_id=context.organization_id,
                    name="Title Race Router",
                    provider_names=[],
                    created_by_user_id=context.user_id,
                )
            )
            await session.commit()
        yield context
    finally:
        async with session_factory() as session:
            await session.execute(
                delete(RoutingRequest).where(
                    RoutingRequest.organization_id == context.organization_id
                )
            )
            await session.execute(
                delete(RoutingConversationTitleState).where(
                    RoutingConversationTitleState.organization_id
                    == context.organization_id
                )
            )
            await session.execute(
                delete(ModelRouter).where(ModelRouter.id == context.router_id)
            )
            await session.execute(
                delete(Organization).where(Organization.id == context.organization_id)
            )
            await session.execute(delete(User).where(User.id == context.user_id))
            await session.commit()
        if schema_was_empty:
            await _drop_test_schema(engine)
        await engine.dispose()


async def _add_request(
    context: _ConcurrencyContext,
    *,
    row_id: str,
    request_id: str,
    conversation_id: str,
) -> None:
    async with context.session_factory() as session:
        session.add(
            RoutingRequest(
                id=row_id,
                organization_id=context.organization_id,
                router_id=context.router_id,
                request_id=request_id,
                source_protocol="anthropic_messages",
                request_kind="user_message",
                conversation_id=conversation_id,
                stream=False,
                zdr=False,
                status="completed",
                message_count=1,
                has_tools=False,
                received_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()


async def test_concurrent_claims_grant_one_generation(
    concurrency_context: _ConcurrencyContext,
) -> None:
    payload = concurrency_context.claim_payload(
        conversation_id=f"claim-conversation-{concurrency_context.suffix}",
        request_id=f"claim-request-{concurrency_context.suffix}",
    )

    async def claim() -> RoutingConversationTitleClaim | None:
        async with concurrency_context.session_factory() as session:
            return await RoutingConversationTitleService().claim(session, payload)

    results = await asyncio.wait_for(asyncio.gather(claim(), claim()), timeout=10)

    assert sum(result is not None for result in results) == 1


async def test_modern_claim_and_legacy_write_grant_one_generation(
    concurrency_context: _ConcurrencyContext,
) -> None:
    conversation_id = f"mixed-conversation-{concurrency_context.suffix}"
    legacy_row_id = f"rr_title_legacy_{concurrency_context.suffix}"
    modern_row_id = f"rr_title_modern_{concurrency_context.suffix}"
    legacy_request_id = f"legacy-request-{concurrency_context.suffix}"
    modern_request_id = f"modern-request-{concurrency_context.suffix}"
    await _add_request(
        concurrency_context,
        row_id=legacy_row_id,
        request_id=legacy_request_id,
        conversation_id=conversation_id,
    )
    await _add_request(
        concurrency_context,
        row_id=modern_row_id,
        request_id=modern_request_id,
        conversation_id=conversation_id,
    )
    payload = concurrency_context.claim_payload(
        conversation_id=conversation_id,
        request_id=modern_request_id,
    )

    async def modern_claim() -> RoutingConversationTitleClaim | None:
        async with concurrency_context.session_factory() as session:
            return await RoutingConversationTitleService().claim(session, payload)

    async def legacy_complete() -> bool:
        async with concurrency_context.session_factory() as session:
            return await RoutingConversationTitleService().complete_legacy(
                session,
                request_id=legacy_row_id,
                title="Legacy Runtime Title",
            )

    modern, legacy = await asyncio.wait_for(
        asyncio.gather(modern_claim(), legacy_complete()),
        timeout=10,
    )
    assert (modern is not None) != legacy

    if modern is not None:
        async with concurrency_context.session_factory() as session:
            assert await RoutingConversationTitleService().complete(
                session,
                request_id=modern_row_id,
                claim_token=modern.token,
                title="Modern Runtime Title",
            )

    async with concurrency_context.session_factory() as session:
        title_rows = await session.execute(
            select(RoutingRequest.conversation_title).where(
                RoutingRequest.id.in_([legacy_row_id, modern_row_id]),
                RoutingRequest.conversation_title.is_not(None),
            )
        )
        assert len(list(title_rows.scalars())) == 1


async def test_modern_and_legacy_completion_race_on_same_request(
    concurrency_context: _ConcurrencyContext,
) -> None:
    row_id = f"rr_title_same_{concurrency_context.suffix}"
    request_id = f"same-request-{concurrency_context.suffix}"
    conversation_id = f"same-request-conversation-{concurrency_context.suffix}"
    await _add_request(
        concurrency_context,
        row_id=row_id,
        request_id=request_id,
        conversation_id=conversation_id,
    )
    async with concurrency_context.session_factory() as session:
        claim = await RoutingConversationTitleService().claim(
            session,
            concurrency_context.claim_payload(
                conversation_id=conversation_id,
                request_id=request_id,
            ),
        )
    assert claim is not None

    async def modern_complete() -> bool:
        async with concurrency_context.session_factory() as session:
            return await RoutingConversationTitleService().complete(
                session,
                request_id=row_id,
                claim_token=claim.token,
                title="Modern Same-Request Title",
            )

    async def legacy_complete() -> bool:
        async with concurrency_context.session_factory() as session:
            return await RoutingConversationTitleService().complete_legacy(
                session,
                request_id=row_id,
                title="Legacy Same-Request Title",
            )

    completion_results = await asyncio.wait_for(
        asyncio.gather(modern_complete(), legacy_complete()),
        timeout=10,
    )
    assert sum(completion_results) == 1

    async with concurrency_context.session_factory() as session:
        title = await session.scalar(
            select(RoutingRequest.conversation_title).where(RoutingRequest.id == row_id)
        )
        assert title in {
            "Modern Same-Request Title",
            "Legacy Same-Request Title",
        }
