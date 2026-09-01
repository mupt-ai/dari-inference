"""Response serialization for routed tool and skill activity."""

from __future__ import annotations

from agent_host.application import (
    RoutingMatchedToolExchange,
    RoutingOrphanToolResult,
    RoutingToolExchange,
    RoutingToolExchangePage,
    RoutingToolSkillActivity,
    RoutingToolSkillDetail,
    RoutingToolSkillInventoryPage,
    RoutingToolSkillItem,
    RoutingUnmatchedToolCall,
)
from agent_host.contracts import (
    RoutingMatchedToolExchangeResponseBody,
    RoutingOrphanToolResultResponseBody,
    RoutingToolExchangeResponseBody,
    RoutingToolExchangesResponseBody,
    RoutingToolSkillAggregateSeriesPointResponseBody,
    RoutingToolSkillActivityResponseBody,
    RoutingToolSkillDetailResponseBody,
    RoutingToolSkillIdentityApiKeyResponseBody,
    RoutingToolSkillIdentityResponseBody,
    RoutingToolSkillInventoryResponseBody,
    RoutingToolSkillItemResponseBody,
    RoutingToolSkillOriginResponseBody,
    RoutingToolSkillSeriesPointResponseBody,
    RoutingToolSkillSourceResponseBody,
    RoutingToolSkillTopIdentityResponseBody,
    RoutingToolSkillVersionResponseBody,
    RoutingUnmatchedToolCallResponseBody,
)


def tool_exchanges_response(
    page: RoutingToolExchangePage,
) -> RoutingToolExchangesResponseBody:
    return RoutingToolExchangesResponseBody(
        total_items=page.total_items,
        items=[tool_exchange_response(item) for item in page.items],
        next_offset=page.next_offset,
    )


def tool_exchange_response(
    exchange: RoutingToolExchange,
) -> RoutingToolExchangeResponseBody:
    if isinstance(exchange, RoutingMatchedToolExchange):
        return RoutingMatchedToolExchangeResponseBody.model_validate(
            exchange,
            from_attributes=True,
        )
    if isinstance(exchange, RoutingUnmatchedToolCall):
        return RoutingUnmatchedToolCallResponseBody.model_validate(
            exchange,
            from_attributes=True,
        )
    if isinstance(exchange, RoutingOrphanToolResult):
        return RoutingOrphanToolResultResponseBody.model_validate(
            exchange,
            from_attributes=True,
        )
    raise TypeError(f"Unsupported tool exchange type: {type(exchange).__name__}.")


def tool_skill_activity_response(
    activity: RoutingToolSkillActivity,
) -> RoutingToolSkillActivityResponseBody:
    return RoutingToolSkillActivityResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        bucket_seconds=activity.bucket_seconds,
        mode=activity.mode,
        total_uses=activity.total_uses,
        total_file_reads=activity.total_file_reads,
        total_items=activity.total_items,
        items_truncated=activity.items_truncated,
        items=[tool_skill_item_response(item) for item in activity.items],
        series=[
            RoutingToolSkillSeriesPointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in activity.series
        ],
        aggregate_series=[
            RoutingToolSkillAggregateSeriesPointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in activity.aggregate_series
        ],
        selected_series_ids=list(activity.selected_series_ids),
    )


def tool_skill_inventory_response(
    page: RoutingToolSkillInventoryPage,
) -> RoutingToolSkillInventoryResponseBody:
    return RoutingToolSkillInventoryResponseBody(
        total_items=page.total_items,
        items=[tool_skill_item_response(item) for item in page.items],
        next_offset=page.next_offset,
    )


def tool_skill_detail_response(
    detail: RoutingToolSkillDetail,
) -> RoutingToolSkillDetailResponseBody:
    return RoutingToolSkillDetailResponseBody(
        from_at=detail.start,
        to_at=detail.end,
        bucket_seconds=detail.bucket_seconds,
        mode=detail.mode,
        item=tool_skill_item_response(detail.item),
        series=[
            RoutingToolSkillSeriesPointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in detail.series
        ],
        identities=[
            RoutingToolSkillIdentityResponseBody(
                id=identity.id,
                identity_type=identity.identity_type,
                name=identity.name,
                detail=identity.detail,
                uses=identity.uses,
                file_reads=identity.file_reads,
                latest_at=identity.latest_at,
                api_keys=[
                    RoutingToolSkillIdentityApiKeyResponseBody.model_validate(
                        api_key,
                        from_attributes=True,
                    )
                    for api_key in identity.api_keys
                ],
            )
            for identity in detail.identities
        ],
        versions=[
            RoutingToolSkillVersionResponseBody.model_validate(
                version,
                from_attributes=True,
            )
            for version in detail.versions
        ],
        sources=[
            RoutingToolSkillSourceResponseBody.model_validate(
                source,
                from_attributes=True,
            )
            for source in detail.sources
        ],
        origins=[
            RoutingToolSkillOriginResponseBody.model_validate(
                origin,
                from_attributes=True,
            )
            for origin in detail.origins
        ],
    )


def tool_skill_item_response(
    item: RoutingToolSkillItem,
) -> RoutingToolSkillItemResponseBody:
    return RoutingToolSkillItemResponseBody(
        capability_id=item.capability_id,
        observed_name=item.observed_name,
        uses=item.uses,
        file_reads=item.file_reads,
        identity_count=item.identity_count,
        top_identity=(
            RoutingToolSkillTopIdentityResponseBody.model_validate(
                item.top_identity,
                from_attributes=True,
            )
            if item.top_identity is not None
            else None
        ),
        latest_at=item.latest_at,
    )
