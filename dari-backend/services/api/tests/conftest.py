"""Test configuration for the API service."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]

if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))


@pytest.fixture(autouse=True)
def _offline_gateway_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep catalog serving offline: tests exercise snapshot prices unless a
    test installs its own feed."""
    from agent_host.application.routing_model_catalog import gateway_prices

    class _EmptyFeed:
        async def prices(self):
            return {}

    monkeypatch.setattr(
        gateway_prices,
        "_feeds",
        {slug: _EmptyFeed() for slug in gateway_prices._feeds},
    )
