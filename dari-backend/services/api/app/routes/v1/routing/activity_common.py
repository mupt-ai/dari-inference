"""Shared query parsing and error translation for routing activity routes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import HTTPException, Query

from agent_host.application import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
    RoutingConversationFilters,
)
from agent_host.contracts import ResolvedProviderKeySource, RoutingRequestStatus


@dataclass(frozen=True, slots=True)
class ActivityQuery:
    start: datetime
    end: datetime
    router_id: str | None
    api_key_ids: tuple[str, ...]
    user_ids: tuple[str, ...]
    models: tuple[str, ...]
    provider: str | None
    status: RoutingRequestStatus | None
    key_source: ResolvedProviderKeySource | None

    def activity_filters(self, *, bucket_seconds: int) -> RoutingActivityFilters:
        return RoutingActivityFilters(
            start=self.start,
            end=self.end,
            bucket_seconds=bucket_seconds,
            router_id=self.router_id,
            api_key_ids=self.api_key_ids,
            user_ids=self.user_ids,
            models=self.models,
            provider=self.provider,
            status=self.status,
            key_source=self.key_source,
        )

    def models_filters(self) -> RoutingActivityModelsFilters:
        return RoutingActivityModelsFilters(
            start=self.start,
            end=self.end,
            router_id=self.router_id,
            api_key_ids=self.api_key_ids,
            user_ids=self.user_ids,
            models=self.models,
            provider=self.provider,
            status=self.status,
            key_source=self.key_source,
        )

    def conversation_filters(
        self,
        *,
        search: str = "",
        sort_by: Literal[
            "last_active",
            "messages",
            "model_steps",
            "model_switches",
            "spend",
            "tokens",
        ] = "last_active",
        sort_direction: Literal["asc", "desc"] = "desc",
        limit: int,
        offset: int,
    ) -> RoutingConversationFilters:
        return RoutingConversationFilters(
            start=self.start,
            end=self.end,
            router_id=self.router_id,
            api_key_ids=self.api_key_ids,
            user_ids=self.user_ids,
            models=self.models,
            provider=self.provider,
            status=self.status,
            key_source=self.key_source,
            search=search,
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=limit,
            offset=offset,
        )


def get_activity_query(
    from_at: datetime = Query(alias="from"),
    to_at: datetime = Query(alias="to"),
    router_id: str | None = Query(default=None),
    api_key_id: list[str] | None = Query(default=None),
    user_id: list[str] | None = Query(default=None),
    model: list[str] | None = Query(default=None),
    provider: str | None = Query(default=None),
    request_status: RoutingRequestStatus | None = Query(
        default=None,
        alias="status",
    ),
    key_source: ResolvedProviderKeySource | None = Query(default=None),
) -> ActivityQuery:
    return ActivityQuery(
        start=from_at,
        end=to_at,
        router_id=router_id,
        api_key_ids=tuple(api_key_id or ()),
        user_ids=tuple(user_id or ()),
        models=tuple(model or ()),
        provider=provider,
        status=request_status,
        key_source=key_source,
    )


@contextmanager
def activity_error_boundary() -> Iterator[None]:
    try:
        yield
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
