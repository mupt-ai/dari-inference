from agent_host.db import Agent, AgentVersion, SourceSnapshot, metadata


def test_models_are_registered_with_metadata() -> None:
    assert Agent.__table__ is metadata.tables["agents"]
    assert AgentVersion.__table__ is metadata.tables["agent_versions"]
    assert SourceSnapshot.__table__ is metadata.tables["source_snapshots"]


def test_source_snapshot_table_has_expected_foreign_relations() -> None:
    agent_version_columns = AgentVersion.__table__.c
    foreign_key_targets = {
        constraint.elements[0].target_fullname
        for constraint in AgentVersion.__table__.foreign_key_constraints
    }

    assert agent_version_columns["agent_id"].nullable is False
    assert agent_version_columns["source_snapshot_id"].nullable is False
    assert foreign_key_targets == {"agents.id", "source_snapshots.id"}
