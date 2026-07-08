from agent_host.db import Base, metadata


def test_metadata_export_matches_declarative_base() -> None:
    assert metadata is Base.metadata
    assert set(metadata.tables) == {
        "agent_webhooks",
        "agents",
        "cost_events",
        "eval_scores",
        "public_benchmark_model_aliases",
        "evals",
        "files",
        "messages",
        "model_router_enabled_models",
        "model_router_eval_imports",
        "organization_api_keys",
        "organization_billing_subscriptions",
        "organization_credentials",
        "organization_credit_grants",
        "organization_invitations",
        "organization_memberships",
        "organizations",
        "model_routers",
        "routing_model_catalog_entries",
        "routing_prefix_entries",
        "routing_requests",
        "sessions",
        "session_batches",
        "session_batch_items",
        "session_sandboxes",
        "session_events",
        "session_runtime_states",
        "session_secrets",
        "storage_bindings",
        "source_snapshots",
        "users",
        "versions",
    }
