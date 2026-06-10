"""Metadata helpers for public benchmark eval scores."""

from __future__ import annotations

from collections.abc import Mapping

PUBLIC_BENCHMARK_METADATA_KEY = "public_benchmark"
PUBLIC_BENCHMARK_SYNC_STATUS_KEY = "sync_status"
PUBLIC_BENCHMARK_SYNC_STATUS_ACTIVE = "active"
PUBLIC_BENCHMARK_SYNC_STATUS_INACTIVE = "inactive"


def is_active_public_benchmark_score(metadata: Mapping[str, object]) -> bool:
    if metadata.get(PUBLIC_BENCHMARK_METADATA_KEY) is not True:
        return True
    return (
        metadata.get(PUBLIC_BENCHMARK_SYNC_STATUS_KEY)
        != PUBLIC_BENCHMARK_SYNC_STATUS_INACTIVE
    )
