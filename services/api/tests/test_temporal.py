from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers import build_test_client


def test_api_startup_leaves_temporal_client_unset_when_temporal_is_disabled() -> None:
    with build_test_client() as client:
        assert client.app.state.temporal_client is None


def test_api_startup_connects_temporal_client_when_configured(monkeypatch) -> None:
    connected_client = SimpleNamespace(name="temporal-client")

    async def fake_create_temporal_client(settings):  # noqa: ANN001
        assert settings.temporal_address == "temporal.example:7233"
        assert settings.temporal_namespace == "agents"
        return connected_client

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )

    with build_test_client(
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
    ) as client:
        assert client.app.state.temporal_client is connected_client


def test_api_startup_fails_when_temporal_connection_fails(monkeypatch) -> None:
    async def fake_create_temporal_client(settings):  # noqa: ANN001
        raise RuntimeError("temporal unavailable")

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )

    with pytest.raises(RuntimeError, match="temporal unavailable"):
        with build_test_client(
            temporal_address="temporal.example:7233",
            temporal_namespace="agents",
        ):
            pass
