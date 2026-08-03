"""Durable logging of routing runtime requests."""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, or_ as sa_or, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import json

from agent_host.contracts import (
    RoutingPendingLeaseIngestPayload,
    RoutingPrefixEntryIngest,
    RoutingPrefixStateIngestPayload,
    RoutingRequestIngestPayload,
)
from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.contracts.helpers.paths import normalize_non_empty_path_part
from agent_host.contracts.helpers.strings import (
    clip_optional_display_string,
    clip_optional_string,
)
from agent_host.db import (
    ModelRouter,
    OrganizationApiKey,
    RoutingPrefixEntry,
    RoutingRequest,
    RoutingToolSkillEvent,
    RoutingToolResultObservation,
)
from agent_host.application.routing import ROUTING_CONVERSATION_LOOKBACK
from agent_host.domain import generate_prefixed_id
from agent_host.execution import ObjectStore

ROUTING_BLOB_CONTENT_TYPE = "application/json"
# Prefix entries are useless for warmth prediction after ~5 minutes and for
# conversation identity after ROUTING_CONVERSATION_LOOKBACK; rows older than
# this are deleted opportunistically on ingest.
ROUTING_PREFIX_RETENTION = timedelta(hours=1)
# The expired-row sweep piggybacks on a random fraction of ingests (the PHP
# session-GC pattern) so high request volume does not race redundant DELETEs;
# expired rows are already invisible to resolve regardless of sweep timing.
# TODO: move this cleanup into a separate deterministic scheduled job instead
# of piggybacking on ingest transactions.
ROUTING_PREFIX_CLEANUP_PROBABILITY = 0.01
# Column hygiene: blobs are the full-fidelity record, so DB columns are
# bounded projections. Oversized JSON becomes a sentinel pointing at the
# blob; text fields are truncated. Reports are never rejected for size.
ROUTING_JSON_COLUMN_MAX_BYTES = 64 * 1024
ERROR_MESSAGE_MAX_CHARS = 2000
MODEL_NAME_MAX_CHARS = 240
REASON_MAX_CHARS = 2000
# A 512-token thinking trace is ~3k chars; the cap only guards against a
# runaway completion being fanned across every recent prefix row.
PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS = 20_000
ERROR_CODE_MAX_CHARS = 120
CONVERSATION_ID_MAX_CHARS = 64
CONVERSATION_TITLE_MAX_CHARS = 80
REASONING_BUCKET_MAX_CHARS = 32


def _scalar_max(session: AsyncSession, left, right):
    """Dialect-portable scalar max: PostgreSQL only has aggregate max."""
    if session.get_bind().dialect.name == "postgresql":
        return func.greatest(left, right)
    return func.max(left, right)


def _prefix_entry_insert(session: AsyncSession):
    """Dialect-specific insert supporting ON CONFLICT DO UPDATE.

    Production runs PostgreSQL; the test suites run SQLite. Both expose the
    same on_conflict_do_update API through their dialect insert constructor.
    """
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        return postgresql_insert(RoutingPrefixEntry)
    if dialect == "sqlite":
        return sqlite_insert(RoutingPrefixEntry)
    raise RuntimeError(f"Unsupported database dialect {dialect!r}.")


def _bounded_json(value: object) -> object:
    if value is None:
        return None
    try:
        encoded = minified_json_dumps(value)
    except (TypeError, ValueError):
        return {"_truncated": True, "reason": "not_json_serializable"}
    size = utf8_size(encoded)
    if size > ROUTING_JSON_COLUMN_MAX_BYTES:
        return {"_truncated": True, "size_bytes": size}
    return json.loads(encoded)


def _zdr_scrubbed_request(
    payload: RoutingRequestIngestPayload,
) -> RoutingRequestIngestPayload:
    """The single ZDR enforcement point: a ZDR request stores no content.

    Every content-bearing field is dropped here, at ingest, so no later
    write path needs ZDR awareness; the row keeps only routing metadata.
    """
    return payload.model_copy(
        update={
            "error_message": None,
            "client_request_json": None,
            "client_response_json": None,
            "selector": (
                None
                if payload.selector is None
                else payload.selector.model_copy(
                    update={
                        "reason": None,
                        "prompt_json": None,
                        "output_text": None,
                    }
                )
            ),
            "prefix_entry": _zdr_scrubbed_prefix_entry(payload.prefix_entry),
            "tool_skill_events": [],
            "tool_result_observations": [],
        }
    )


def _zdr_scrubbed_prefix_entry(
    entry: RoutingPrefixEntryIngest | None,
) -> RoutingPrefixEntryIngest | None:
    if entry is None:
        return None
    return entry.model_copy(
        update={
            "reason": None,
            "pending_lease_reason": None,
            "pending_lease_output_text": None,
        }
    )


@dataclass(frozen=True, slots=True)
class RoutingRequestLogResult:
    id: str
    created: bool


class RoutingRequestLogService:
    """Persists one routing request report: blobs, the log row, prefix state."""

    def __init__(
        self,
        *,
        object_store: ObjectStore,
        bucket: str,
        cleanup_probability: float = ROUTING_PREFIX_CLEANUP_PROBABILITY,
    ) -> None:
        self._object_store = object_store
        self._bucket = bucket
        self._cleanup_probability = cleanup_probability

    async def record_request(
        self,
        session: AsyncSession,
        payload: RoutingRequestIngestPayload,
    ) -> RoutingRequestLogResult:
        existing_id = await self._existing_request_id(session, payload.request_id)
        if existing_id is not None:
            return RoutingRequestLogResult(id=existing_id, created=False)
        router = await self._require_router_in_organization(
            session,
            organization_id=payload.organization_id,
            router_id=payload.router_id,
            api_key_id=payload.api_key_id,
        )
        # A router toggled to ZDR after this request resolved but before its
        # fire-and-forget report landed must not have content persisted; honor
        # whichever of the snapshot and the current setting is stricter.
        zdr = payload.zdr or router.zdr
        if zdr:
            payload = _zdr_scrubbed_request(payload)

        request_pk = generate_prefixed_id("rreq")
        blob_keys = await self._write_blobs(payload, request_pk=request_pk)
        session.add(
            self._build_request_row(
                payload,
                zdr=zdr,
                request_pk=request_pk,
                blob_keys=blob_keys,
            )
        )
        session.add_all(
            RoutingToolSkillEvent(
                id=generate_prefixed_id("rtse"),
                routing_request_id=request_pk,
                event_type=event.event_type,
                tool_call_id=event.tool_call_id,
                exchange_context_hash=event.exchange_context_hash,
                capability_id=event.capability_id,
                observed_name=event.observed_name,
                skill_version=event.skill_version,
                evidence_source=event.evidence_source,
                ordinal=event.ordinal,
            )
            for event in payload.tool_skill_events
        )
        session.add_all(
            RoutingToolResultObservation(
                id=generate_prefixed_id("rtro"),
                routing_request_id=request_pk,
                tool_call_id=observation.tool_call_id,
                exchange_context_hash=observation.exchange_context_hash,
                ordinal=observation.ordinal,
            )
            for observation in payload.tool_result_observations
        )
        # Everything from here to commit can raise IntegrityError: the
        # prefix-state queries autoflush the pending row, so a violation may
        # surface before commit() does. The expected case is a concurrent
        # duplicate request_id, but any constraint failure lands here — and
        # cleaning up this attempt's blobs is right in every case, because a
        # row that never commits must not leave orphans behind.
        try:
            await self._apply_prefix_state(
                session,
                router_id=payload.router_id,
                received_at=payload.received_at,
                prefix_entry=payload.prefix_entry,
                touched_prefix_hash=payload.touched_prefix_hash,
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            for object_key in blob_keys.values():
                if object_key is None:
                    continue
                try:
                    await self._object_store.delete_object(
                        bucket=self._bucket, object_key=object_key
                    )
                except Exception:  # noqa: BLE001 - cleanup must never fail ingest
                    pass
            # Duplicate-request_id race: return the winner. Anything else has
            # no winning row and re-raises.
            existing_id = await self._existing_request_id(session, payload.request_id)
            if existing_id is None:
                raise
            return RoutingRequestLogResult(id=existing_id, created=False)
        return RoutingRequestLogResult(id=request_pk, created=True)

    async def record_prefix_state(
        self,
        session: AsyncSession,
        payload: RoutingPrefixStateIngestPayload,
    ) -> bool:
        """Apply one turn's prefix entry and touch ahead of its full report.

        The full report re-applies the same state later; the freshness
        guards make that second application a no-op, so both orders and
        duplicates are safe. Returns False (after rollback) on constraint
        races instead of failing the caller — the full report is the
        fallback writer.
        """
        router = await self._require_router_in_organization(
            session,
            organization_id=payload.organization_id,
            router_id=payload.router_id,
            api_key_id=None,
        )
        prefix_entry = (
            _zdr_scrubbed_prefix_entry(payload.prefix_entry)
            if payload.zdr or router.zdr
            else payload.prefix_entry
        )
        try:
            await self._apply_prefix_state(
                session,
                router_id=payload.router_id,
                received_at=payload.received_at,
                prefix_entry=prefix_entry,
                touched_prefix_hash=payload.touched_prefix_hash,
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return False
        return True

    async def record_pending_lease(
        self,
        session: AsyncSession,
        payload: RoutingPendingLeaseIngestPayload,
    ) -> int:
        """Stamp or clear the conversation's prefetched lease decision.

        Every recent row of the conversation is updated: the prefetch lands
        asynchronously, and the expiry turn's resolve must find the result on
        whichever row is deepest by then.
        """
        lease = payload.pending_lease
        zdr = bool(
            await session.scalar(
                select(ModelRouter.zdr).where(ModelRouter.id == payload.router_id)
            )
        )
        if zdr and lease is not None:
            lease = lease.model_copy(update={"reason": None, "output_text": None})
        cutoff = datetime.now(tz=UTC) - ROUTING_CONVERSATION_LOOKBACK
        result = await session.execute(
            update(RoutingPrefixEntry)
            .where(
                RoutingPrefixEntry.router_id == payload.router_id,
                RoutingPrefixEntry.conversation_id == payload.conversation_id,
                RoutingPrefixEntry.updated_at > cutoff,
                # Generation fence: a write decided at a shallower conversation
                # depth than the last applied one is a stale prefetch.
                sa_or(
                    RoutingPrefixEntry.pending_lease_decided_at_depth.is_(None),
                    RoutingPrefixEntry.pending_lease_decided_at_depth
                    <= payload.decided_at_depth,
                ),
            )
            # The in-Python criteria evaluator chokes on naive-vs-aware
            # datetime comparison under SQLite; fetch-free synchronization is
            # correct here because no loaded entries are reused after this.
            .execution_options(synchronize_session=False)
            .values(
                pending_lease_model=None if lease is None else lease.model,
                pending_lease_reasoning_effort=(
                    None if lease is None else lease.reasoning_effort
                ),
                pending_lease_turns=None if lease is None else lease.turns,
                pending_lease_reason=None if lease is None else lease.reason,
                pending_lease_output_text=(
                    None
                    if lease is None
                    else clip_optional_string(
                        lease.output_text,
                        max_chars=PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS,
                    )
                ),
                pending_lease_decided_at_depth=payload.decided_at_depth,
            )
        )
        await session.commit()
        return int(result.rowcount or 0)

    async def record_conversation_title(
        self,
        session: AsyncSession,
        request_id: str,
        title: str,
    ) -> bool:
        """Store one sanitized title unless retention policy forbids it."""
        normalized = clip_optional_display_string(
            title,
            max_chars=CONVERSATION_TITLE_MAX_CHARS,
        )
        if normalized is None:
            return False
        result = await session.execute(
            update(RoutingRequest)
            .where(
                RoutingRequest.id == request_id,
                RoutingRequest.conversation_title.is_(None),
                RoutingRequest.zdr.is_(False),
                RoutingRequest.router_id.in_(
                    select(ModelRouter.id).where(ModelRouter.zdr.is_(False))
                ),
            )
            .values(conversation_title=normalized)
        )
        await session.commit()
        return result.rowcount == 1

    async def _write_blobs(
        self,
        payload: RoutingRequestIngestPayload,
        *,
        request_pk: str,
    ) -> dict[str, str | None]:
        """Write the content blobs concurrently; returns object key per kind."""
        selector = payload.selector
        texts: dict[str, str | None] = {
            "client_request": payload.client_request_json,
            "client_response": payload.client_response_json,
            "selector_prompt": selector.prompt_json if selector else None,
            "selector_output": selector.output_text if selector else None,
        }
        keys = await asyncio.gather(
            *(
                self._write_blob(payload, request_pk=request_pk, kind=kind, text=text)
                for kind, text in texts.items()
            )
        )
        return dict(zip(texts, keys, strict=True))

    def _build_request_row(
        self,
        payload: RoutingRequestIngestPayload,
        *,
        zdr: bool,
        request_pk: str,
        blob_keys: dict[str, str | None],
    ) -> RoutingRequest:
        selector = payload.selector
        selector_usage = selector.usage if selector is not None else None
        call = payload.provider_call
        call_usage = call.usage if call is not None else None
        wrote_blobs = any(key is not None for key in blob_keys.values())

        return RoutingRequest(
            id=request_pk,
            organization_id=payload.organization_id,
            router_id=payload.router_id,
            api_key_id=payload.api_key_id,
            attributed_user_id=payload.attributed_user_id,
            request_id=payload.request_id,
            client_request_id=payload.client_request_id,
            source_protocol=payload.source_protocol,
            request_kind=payload.request_kind,
            conversation_id=clip_optional_string(
                payload.conversation_id, max_chars=CONVERSATION_ID_MAX_CHARS
            ),
            prefix_match_depth=payload.prefix_match_depth,
            prefix_warm_tokens=payload.prefix_warm_tokens,
            prefix_hash=(
                payload.prefix_entry.prefix_hash
                if payload.prefix_entry is not None
                else None
            ),
            stream=payload.stream,
            zdr=zdr,
            status=payload.status,
            error_code=clip_optional_string(
                payload.error_code, max_chars=ERROR_CODE_MAX_CHARS
            ),
            # Provider errors can echo request content; ZDR retains the
            # code only. Secret scrubbing happens reporter-side.
            error_message=clip_optional_string(
                payload.error_message,
                max_chars=ERROR_MESSAGE_MAX_CHARS,
            ),
            message_count=payload.message_count,
            has_tools=payload.has_tools,
            request_metadata=_bounded_json(payload.request_metadata),
            selected_model=clip_optional_string(
                payload.selected_model, max_chars=MODEL_NAME_MAX_CHARS
            ),
            selected_provider=payload.selected_provider,
            provider_key_source=payload.provider_key_source,
            blob_bucket=self._bucket if wrote_blobs else None,
            request_blob_key=blob_keys["client_request"],
            response_blob_key=blob_keys["client_response"],
            selector_prompt_blob_key=blob_keys["selector_prompt"],
            selector_output_blob_key=blob_keys["selector_output"],
            selector_model=(
                clip_optional_string(
                    selector.selector_model, max_chars=MODEL_NAME_MAX_CHARS
                )
                if selector
                else None
            ),
            selector_candidate_models=(
                _bounded_json(list(selector.candidate_models)) if selector else None
            ),
            selector_evals=(
                _bounded_json(
                    [
                        {"id": record.id, "name": record.name}
                        for record in selector.evals
                    ]
                )
                if selector
                else None
            ),
            selector_cost_estimates=(
                _bounded_json(selector.cost_estimates) if selector else None
            ),
            selector_previous_model=(
                clip_optional_string(
                    selector.previous_model, max_chars=MODEL_NAME_MAX_CHARS
                )
                if selector
                else None
            ),
            selector_reason=(
                clip_optional_string(selector.reason, max_chars=REASON_MAX_CHARS)
                if selector
                else None
            ),
            selector_input_tokens=(
                selector_usage.input_tokens if selector_usage else None
            ),
            selector_cache_read_tokens=(
                selector_usage.cache_read_tokens if selector_usage else None
            ),
            selector_cache_write_tokens=(
                selector_usage.cache_write_tokens if selector_usage else None
            ),
            selector_output_tokens=(
                selector_usage.output_tokens if selector_usage else None
            ),
            selector_input_cost_usd=(
                selector_usage.input_cost_usd if selector_usage else None
            ),
            selector_cache_read_cost_usd=(
                selector_usage.cache_read_cost_usd if selector_usage else None
            ),
            selector_cache_write_cost_usd=(
                selector_usage.cache_write_cost_usd if selector_usage else None
            ),
            selector_output_cost_usd=(
                selector_usage.output_cost_usd if selector_usage else None
            ),
            selector_total_cost_usd=(
                selector_usage.total_cost_usd if selector_usage else None
            ),
            selector_pricing_known=(
                selector_usage.pricing_known if selector_usage else None
            ),
            decision_details=_bounded_json(payload.decision_details),
            provider_stop_reason=call.stop_reason if call else None,
            provider_input_tokens=call_usage.input_tokens if call_usage else None,
            provider_cache_read_tokens=(
                call_usage.cache_read_tokens if call_usage else None
            ),
            provider_cache_write_tokens=(
                call_usage.cache_write_tokens if call_usage else None
            ),
            provider_output_tokens=call_usage.output_tokens if call_usage else None,
            provider_total_tokens=call_usage.total_tokens if call_usage else None,
            provider_input_cost_usd=call_usage.input_cost_usd if call_usage else None,
            provider_cache_read_cost_usd=(
                call_usage.cache_read_cost_usd if call_usage else None
            ),
            provider_cache_write_cost_usd=(
                call_usage.cache_write_cost_usd if call_usage else None
            ),
            provider_output_cost_usd=(
                call_usage.output_cost_usd if call_usage else None
            ),
            provider_total_cost_usd=(call_usage.total_cost_usd if call_usage else None),
            provider_pricing_known=(call_usage.pricing_known if call_usage else None),
            selector_latency_ms=payload.selector_latency_ms,
            provider_latency_ms=payload.provider_latency_ms,
            total_latency_ms=payload.total_latency_ms,
            received_at=payload.received_at,
            completed_at=payload.completed_at,
            benchmark_replay_cost_usd=payload.benchmark_replay_cost_usd,
            metadata_json={
                "organization_id": payload.organization_id,
                "router_id": payload.router_id,
                "cost_source": "pi_registry",
            },
        )

    async def _apply_prefix_state(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        received_at: datetime,
        prefix_entry: RoutingPrefixEntryIngest | None,
        touched_prefix_hash: str | None,
    ) -> None:
        now = datetime.now(tz=UTC)
        # Provider prompt caches are read/written at the START of the serving
        # request (verified empirically: a probe 6m13s after start but 3m47s
        # after a long generation's completion misses), so entry freshness is
        # stamped with received_at, never ingest time.
        cache_clock = received_at
        if prefix_entry is not None:
            entry = prefix_entry
            values = {
                "prefix_hash": entry.prefix_hash,
                "loose_prefix_hash": entry.loose_prefix_hash,
                "router_id": router_id,
                "conversation_id": clip_optional_string(
                    entry.conversation_id,
                    max_chars=CONVERSATION_ID_MAX_CHARS,
                ),
                "model": clip_optional_string(
                    entry.model, max_chars=MODEL_NAME_MAX_CHARS
                ),
                "next_model": clip_optional_string(
                    entry.next_model, max_chars=MODEL_NAME_MAX_CHARS
                ),
                "next_reasoning_effort": entry.next_reasoning_effort,
                "message_depth": entry.message_depth,
                "block_depth": entry.block_depth,
                "input_tokens": entry.input_tokens,
                "cache_read_tokens": entry.cache_read_tokens,
                "cache_write_tokens": entry.cache_write_tokens,
                "prompt_tokens": entry.prompt_tokens,
                "benchmark_replay_depth": entry.benchmark_replay_depth,
                "tool_choice_fp": entry.tool_choice_fp,
                "response_format_fp": entry.response_format_fp,
                "reasoning_bucket": clip_optional_string(
                    entry.reasoning_bucket,
                    max_chars=REASONING_BUCKET_MAX_CHARS,
                ),
                "lease_turns_remaining": entry.lease_turns_remaining,
                "pending_lease_model": entry.pending_lease_model,
                "pending_lease_reasoning_effort": entry.pending_lease_reasoning_effort,
                "pending_lease_turns": entry.pending_lease_turns,
                "pending_lease_reason": entry.pending_lease_reason,
                "pending_lease_output_text": clip_optional_string(
                    entry.pending_lease_output_text,
                    max_chars=PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS,
                ),
                # Every row carries a fence at its own conversation depth so a
                # slow prefetch decided earlier cannot stamp rows appended
                # after a newer clear or stamp (the fence column is never
                # NULL-writable on post-feature rows).
                "pending_lease_decided_at_depth": entry.block_depth,
                "reason": clip_optional_string(
                    entry.reason, max_chars=REASON_MAX_CHARS
                ),
                "updated_at": cache_clock,
            }
            # The fast prefix-state write and the full report both apply this
            # entry, concurrently and in either order, so the write must be a
            # single atomic upsert: a SELECT-then-merge would let the loser of
            # an INSERT race abort its whole transaction (for the full report,
            # that would drop the request row). Freshness only advances — two
            # requests can produce the same entry hash when the identical turn
            # is served twice (client retry), and a delayed application of the
            # earlier one must not backdate a newer write or touch.
            insert_entry = _prefix_entry_insert(session)
            await session.execute(
                insert_entry.values(**values).on_conflict_do_update(
                    index_elements=[RoutingPrefixEntry.prefix_hash],
                    set_={
                        **{
                            key: value
                            for key, value in values.items()
                            # Pending-lease state is owned by record_pending_lease;
                            # a turn's re-application must not wipe a stamp that
                            # landed between the fast write and the full report.
                            if key
                            not in (
                                "prefix_hash",
                                "pending_lease_model",
                                "pending_lease_reasoning_effort",
                                "pending_lease_turns",
                                "pending_lease_reason",
                                "pending_lease_output_text",
                                "pending_lease_decided_at_depth",
                            )
                        },
                        # Re-application must not lower a fence a deeper
                        # clear or stamp already raised on this row. Scalar
                        # two-argument max is `greatest` on PostgreSQL and
                        # `max` on SQLite.
                        "pending_lease_decided_at_depth": _scalar_max(
                            session,
                            func.coalesce(
                                RoutingPrefixEntry.pending_lease_decided_at_depth, 0
                            ),
                            entry.block_depth,
                        ),
                    },
                    where=RoutingPrefixEntry.updated_at < cache_clock,
                )
            )
        if touched_prefix_hash is not None:
            # Out-of-order ingest must not move a fresher entry's clock
            # backward; freshness only advances.
            await session.execute(
                update(RoutingPrefixEntry)
                .where(
                    RoutingPrefixEntry.prefix_hash == touched_prefix_hash,
                    RoutingPrefixEntry.updated_at < cache_clock,
                )
                .values(updated_at=cache_clock)
                .execution_options(synchronize_session="fetch")
            )
        if random.random() < self._cleanup_probability:
            await session.execute(
                delete(RoutingPrefixEntry)
                .where(RoutingPrefixEntry.updated_at < now - ROUTING_PREFIX_RETENTION)
                .execution_options(synchronize_session="fetch")
            )

    async def _require_router_in_organization(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        router_id: str,
        api_key_id: str | None,
    ) -> ModelRouter:
        """Reject reports whose org/router pairing is wrong.

        FKs only verify each id exists; this stops a buggy reporter from
        attributing one org's traffic to another org's router. Soft-deleted
        routers are still accepted: a request served moments before deletion
        legitimately ingests after it.
        """
        router = await session.get(ModelRouter, router_id)
        if router is None or router.organization_id != organization_id:
            raise ValueError(
                "Router does not exist or does not belong to the organization."
            )
        if api_key_id is not None:
            api_key = await session.get(OrganizationApiKey, api_key_id)
            if api_key is None or api_key.organization_id != organization_id:
                raise ValueError(
                    "API key does not exist or does not belong to the organization."
                )
        return router

    async def _existing_request_id(
        self, session: AsyncSession, request_id: str
    ) -> str | None:
        result = await session.execute(
            select(RoutingRequest.id).where(RoutingRequest.request_id == request_id)
        )
        return result.scalar_one_or_none()

    async def _write_blob(
        self,
        payload: RoutingRequestIngestPayload,
        *,
        request_pk: str,
        kind: str,
        text: str | None,
    ) -> str | None:
        if text is None:
            return None
        organization_part = normalize_non_empty_path_part(
            payload.organization_id, "organization_id"
        )
        object_key = f"routing/{organization_part}/{request_pk}/{kind}.json"
        await self._object_store.write_object(
            bucket=self._bucket,
            object_key=object_key,
            content_type=ROUTING_BLOB_CONTENT_TYPE,
            payload=text.encode("utf-8"),
        )
        return object_key
