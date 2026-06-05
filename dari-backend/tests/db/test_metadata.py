from agent_host.db import Base, metadata


def test_metadata_export_matches_declarative_base() -> None:
    assert metadata is Base.metadata
    assert set(metadata.tables) == {
        "agent_webhooks",
        "agents",
        "cost_events",
        "files",
        "messages",
        "organization_api_keys",
        "organization_billing_subscriptions",
        "organization_credentials",
        "organization_credit_grants",
        "organization_invitations",
        "organization_memberships",
        "organizations",
        "routing_api_keys",
        "routing_generations",
        "routing_provider_calls",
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
