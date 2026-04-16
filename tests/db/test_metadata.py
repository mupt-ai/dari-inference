from agent_host.db import Base, metadata


def test_metadata_export_matches_declarative_base() -> None:
    assert metadata is Base.metadata
    assert set(metadata.tables) == {
        "agents",
        "execution_backends",
        "files",
        "messages",
        "message_events",
        "organization_api_keys",
        "organization_credentials",
        "organization_invitations",
        "organization_memberships",
        "organizations",
        "prepared_runtime_refs",
        "sessions",
        "session_sandboxes",
        "session_events",
        "session_runtime_states",
        "storage_bindings",
        "source_snapshots",
        "users",
        "versions",
    }
