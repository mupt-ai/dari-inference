from agent_host.db import Base, metadata


def test_metadata_export_matches_declarative_base() -> None:
    assert metadata is Base.metadata
    assert set(metadata.tables) == {
        "agents",
        "files",
        "messages",
        "session_executions",
        "sessions",
        "source_snapshots",
        "versions",
    }
