from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

from fastapi import HTTPException
import pytest

from agent_host.contracts.routing_request_costs_api import (
    RoutingRequestCostsPayload,
    RoutingRequestCostsResponse,
)
from app.routes.internal import routing


@pytest.mark.asyncio
async def test_internal_pricing_route_authenticates_before_query(monkeypatch) -> None:
    lookup = AsyncMock(return_value=RoutingRequestCostsResponse(data=[], complete=True))
    monkeypatch.setattr(routing, "request_costs", lookup)
    payload = RoutingRequestCostsPayload(
        api_key="client", request_ids=[UUID("35fcb4c6-5902-40a7-adfe-e9289cab6855")]
    )
    settings = SimpleNamespace(routing_internal_token="internal")
    for token in [None, "wrong"]:
        with pytest.raises(HTTPException) as exc:
            await routing.get_routing_request_costs(
                payload, token, settings, None, None
            )
        assert exc.value.status_code == 401
    lookup.assert_not_awaited()
    result = await routing.get_routing_request_costs(
        payload, "internal", settings, None, None
    )
    assert result.data == []
    lookup.return_value = None
    with pytest.raises(HTTPException) as exc:
        await routing.get_routing_request_costs(
            payload, "internal", settings, None, None
        )
    assert exc.value.status_code == 401
