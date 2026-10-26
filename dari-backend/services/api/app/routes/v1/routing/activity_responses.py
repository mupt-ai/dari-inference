"""Response serialization for routing activity aggregates."""

from __future__ import annotations

import dataclasses

from agent_host.application import (
    RoutingActivityFilterOptions,
    RoutingActivityModels,
    RoutingActivityOverview,
    RoutingActivityPeopleKeys,
    RoutingActivityPeopleSeries,
    RoutingActivitySeries,
    RoutingActivitySeriesPoint,
    RoutingActivitySummary,
    RoutingActivityRouters,
)
from agent_host.contracts import (
    RoutingActivityActivePeoplePointResponseBody,
    RoutingActivityApiKeyOptionResponseBody,
    RoutingActivityApiKeyResponseBody,
    RoutingActivityComparisonUserResponseBody,
    RoutingActivityFilterOptionsResponseBody,
    RoutingActivityIdentityResponseBody,
    RoutingActivityKeySourceResponseBody,
    RoutingActivityModelMixResponseBody,
    RoutingActivityModelOptionResponseBody,
    RoutingActivityModelResponseBody,
    RoutingActivityModelsResponseBody,
    RoutingActivityModelsSummaryResponseBody,
    RoutingActivityModelTransitionResponseBody,
    RoutingActivityOverviewResponseBody,
    RoutingActivityPeopleKeysResponseBody,
    RoutingActivityPeopleSeriesResponseBody,
    RoutingActivityPersonSeriesPointResponseBody,
    RoutingActivityRouterOptionResponseBody,
    RoutingActivityRouterSeriesPointResponseBody,
    RoutingActivityRoutersResponseBody,
    RoutingActivityRouterSummaryResponseBody,
    RoutingActivitySeriesPointResponseBody,
    RoutingActivitySeriesResponseBody,
    RoutingActivitySummaryResponseBody,
    RoutingActivityUserOptionResponseBody,
)


def overview_response(
    overview: RoutingActivityOverview,
) -> RoutingActivityOverviewResponseBody:
    return RoutingActivityOverviewResponseBody(
        from_at=overview.start,
        to_at=overview.end,
        bucket_seconds=overview.bucket_seconds,
        summary=_summary_response(overview.summary),
        series=_series_points_response(overview.series),
        model_mix=[
            RoutingActivityModelMixResponseBody.model_validate(
                model_mix,
                from_attributes=True,
            )
            for model_mix in overview.model_mix
        ],
        api_keys=[
            RoutingActivityApiKeyResponseBody.model_validate(
                api_key,
                from_attributes=True,
            )
            for api_key in overview.api_keys
        ],
        key_sources=[
            RoutingActivityKeySourceResponseBody.model_validate(
                key_source,
                from_attributes=True,
            )
            for key_source in overview.key_sources
        ],
    )


def series_response(
    activity: RoutingActivitySeries,
) -> RoutingActivitySeriesResponseBody:
    return RoutingActivitySeriesResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        bucket_seconds=activity.bucket_seconds,
        summary=_summary_response(activity.summary),
        series=_series_points_response(activity.series),
    )


def routers_response(
    activity: RoutingActivityRouters,
) -> RoutingActivityRoutersResponseBody:
    return RoutingActivityRoutersResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        bucket_seconds=activity.bucket_seconds,
        routers=[
            RoutingActivityRouterSummaryResponseBody(
                router_id=router.router_id,
                messages_sent=router.messages_sent,
                completed_requests=router.completed_requests,
                provider_error_requests=router.provider_error_requests,
                selector_error_requests=router.selector_error_requests,
                aborted_requests=router.aborted_requests,
                provider_spend_usd=router.provider_spend_usd,
                savings_vs_most_expensive_usd=(router.savings_vs_most_expensive_usd),
                series=[
                    RoutingActivityRouterSeriesPointResponseBody.model_validate(
                        point,
                        from_attributes=True,
                    )
                    for point in router.series
                ],
            )
            for router in activity.routers
        ],
    )


def models_response(
    activity: RoutingActivityModels,
) -> RoutingActivityModelsResponseBody:
    total_switches = (
        activity.summary.model_switches + activity.summary.thinking_level_switches
    )
    return RoutingActivityModelsResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        summary=RoutingActivityModelsSummaryResponseBody.model_validate(
            activity.summary,
            from_attributes=True,
        ),
        models=[
            RoutingActivityModelResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in activity.models
        ],
        transitions=[
            RoutingActivityModelTransitionResponseBody.model_validate(
                {
                    **dataclasses.asdict(item),
                    "switch_share": (
                        item.occurrences / total_switches if total_switches else 0.0
                    ),
                }
            )
            for item in activity.transitions
        ],
    )


def filter_options_response(
    options: RoutingActivityFilterOptions,
) -> RoutingActivityFilterOptionsResponseBody:
    return RoutingActivityFilterOptionsResponseBody(
        routers=[
            RoutingActivityRouterOptionResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in options.routers
        ],
        api_keys=[
            RoutingActivityApiKeyOptionResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in options.api_keys
        ],
        users=[
            RoutingActivityUserOptionResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in options.users
        ],
        models=[
            RoutingActivityModelOptionResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in options.models
        ],
        providers=list(options.providers),
    )


def people_keys_response(
    activity: RoutingActivityPeopleKeys,
) -> RoutingActivityPeopleKeysResponseBody:
    return RoutingActivityPeopleKeysResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        identities=[
            RoutingActivityIdentityResponseBody.model_validate(
                identity,
                from_attributes=True,
            )
            for identity in activity.identities
        ],
        identity_count=activity.identity_count,
        limit=activity.limit,
        offset=activity.offset,
        next_offset=activity.next_offset,
    )


def people_series_response(
    activity: RoutingActivityPeopleSeries,
) -> RoutingActivityPeopleSeriesResponseBody:
    return RoutingActivityPeopleSeriesResponseBody(
        from_at=activity.start,
        to_at=activity.end,
        bucket_seconds=activity.bucket_seconds,
        active_people_series=[
            RoutingActivityActivePeoplePointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in activity.active_people_series
        ],
        comparison_users=[
            RoutingActivityComparisonUserResponseBody.model_validate(
                user,
                from_attributes=True,
            )
            for user in activity.comparison_users
        ],
        people_series=[
            RoutingActivityPersonSeriesPointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in activity.people_series
        ],
    )


def _summary_response(
    summary: RoutingActivitySummary,
) -> RoutingActivitySummaryResponseBody:
    return RoutingActivitySummaryResponseBody.model_validate(
        summary,
        from_attributes=True,
    )


def _series_points_response(
    points: tuple[RoutingActivitySeriesPoint, ...],
) -> list[RoutingActivitySeriesPointResponseBody]:
    return [
        RoutingActivitySeriesPointResponseBody.model_validate(
            point,
            from_attributes=True,
        )
        for point in points
    ]
