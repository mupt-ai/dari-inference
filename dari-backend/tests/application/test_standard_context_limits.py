from agent_host.application.routing_model_catalog.loader import (
    built_in_router_model_offerings,
)
from agent_host.application.routing_model_catalog.execution import (
    execution_config_from_entry,
)
from agent_host.contracts.routing_api import RouterModelResponseBody


def test_standard_context_limits_reach_catalog_and_execution():
    entries = built_in_router_model_offerings()
    for entry in entries:
        limit = entry.standard_context_limit
        assert execution_config_from_entry(entry).standard_context_limit == limit
        response = RouterModelResponseBody.model_validate(entry, from_attributes=True)
        assert response.standard_context_limit == limit
        if entry.id.startswith("openai/gpt-"):
            assert limit == 272_000
        elif entry.id in {"xai/grok-4.6", "xai/grok-4.7"} and entry.provider != "azure":
            assert limit == 200_000
        else:
            assert limit is None
        if limit is not None:
            assert 0 < limit <= entry.context_window
