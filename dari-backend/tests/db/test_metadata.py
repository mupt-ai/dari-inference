from agent_host.db import Base, metadata


def test_metadata_export_matches_declarative_base() -> None:
    assert metadata is Base.metadata
    assert set(metadata.tables) == {
        "billing_funding_receipts",
        "billing_purchase_operations",
        "cost_events",
        "eval_scores",
        "evals",
        "model_router_enabled_models",
        "model_router_eval_imports",
        "model_router_provider_credential_bindings",
        "metronome_webhook_receipts",
        "organization_api_keys",
        "organization_billing_state",
        "organization_billing_subscriptions",
        "organization_credentials",
        "organization_credit_grants",
        "organization_invitations",
        "organization_memberships",
        "organizations",
        "model_routers",
        "routing_billing_events",
        "routing_model_catalog_entries",
        "routing_prefix_entries",
        "routing_requests",
        "routing_request_leases",
        "router_templates",
        "routing_tool_result_observations",
        "routing_tool_skill_events",
        "users",
    }
