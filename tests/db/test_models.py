from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB

from agent_host.db import (
    Agent,
    File,
    MESSAGE_STATUS_VALUES,
    Message,
    MessageEvent,
    Session,
    SourceSnapshot,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus


def test_models_are_registered_with_metadata() -> None:
    assert Agent.__table__ is metadata.tables["agents"]
    assert File.__table__ is metadata.tables["files"]
    assert Message.__table__ is metadata.tables["messages"]
    assert MessageEvent.__table__ is metadata.tables["message_events"]
    assert Session.__table__ is metadata.tables["sessions"]
    assert SourceSnapshot.__table__ is metadata.tables["source_snapshots"]
    assert Version.__table__ is metadata.tables["versions"]


def test_message_status_values_are_stable() -> None:
    assert tuple(status.value for status in MessageStatus) == MESSAGE_STATUS_VALUES


def test_version_model_tracks_snapshot_and_runtime_metadata() -> None:
    table = Version.__table__

    assert {
        "id",
        "agent_id",
        "source_snapshot_id",
        "manifest_json",
        "source_bundle_key",
        "source_metadata",
        "runtime_metadata_json",
        "created_by_principal_id",
        "created_at",
    } <= set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_versions_agent_id",
        "ix_versions_source_snapshot_id",
    }
    assert isinstance(table.c.manifest_json.type, JSONB)
    assert isinstance(table.c.source_metadata.type, JSONB)
    assert isinstance(table.c.runtime_metadata_json.type, JSONB)

    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }

    assert foreign_key_targets == {"agents.id", "source_snapshots.id"}


def test_source_snapshot_table_has_expected_indexes() -> None:
    table = SourceSnapshot.__table__

    assert {
        "id",
        "status",
        "storage_provider",
        "bucket",
        "object_key",
        "archive_format",
        "size_bytes",
        "archive_sha256",
        "origin",
        "git_commit_sha",
        "git_ref",
        "git_dirty",
        "ci_provider",
        "ci_run_id",
        "ci_run_url",
        "metadata_json",
        "created_by_principal_id",
        "failure_reason",
        "created_at",
        "uploaded_at",
        "verified_at",
    } == set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_source_snapshots_created_by_principal_id",
        "ix_source_snapshots_status",
    }


def test_session_model_tracks_last_message_summary() -> None:
    table = Session.__table__

    assert {"agent_id", "version_id", "last_message_id", "last_message_status"} <= set(
        table.c.keys()
    )
    assert {index.name for index in table.indexes} == {
        "ix_sessions_agent_id",
        "ix_sessions_last_message_id",
        "ix_sessions_version_id",
    }

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "ck_sessions_last_message_status_valid" in constraints
    assert "queued" in constraints["ck_sessions_last_message_status_valid"]


def test_message_model_uses_metadata_column_name_and_status_checks() -> None:
    table = Message.__table__

    assert "sequence_number" in table.c.keys()
    assert isinstance(table.c.parts.type, JSONB)
    assert isinstance(table.c["metadata"].type, JSONB)
    assert Message.message_metadata.property.columns[0].name == "metadata"

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "attempt >= 1" in constraints["ck_messages_attempt_positive"]
    assert "completed" in constraints["ck_messages_status_valid"]
    assert "sequence_number >= 1" in constraints["ck_messages_sequence_number_positive"]
    assert {index.name for index in table.indexes} == {
        "ix_messages_session_id_created_at"
    }
    assert {
        constraint.name
        for constraint in table.constraints
        if getattr(constraint, "name", None)
    } >= {"uq_messages_session_id_sequence_number"}


def test_file_model_tracks_uploaded_file_metadata() -> None:
    table = File.__table__

    assert set(table.c.keys()) == {
        "id",
        "filename",
        "size_bytes",
        "content_type",
        "bucket",
        "storage_key",
        "created_by_principal_id",
        "created_at",
    }
    assert {index.name for index in table.indexes} == {
        "ix_files_created_by_principal_id"
    }

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "size_bytes >= 0" in constraints["ck_files_size_bytes_non_negative"]


def test_message_event_model_tracks_ordered_message_events() -> None:
    table = MessageEvent.__table__

    assert set(table.c.keys()) == {
        "message_id",
        "sequence_number",
        "session_id",
        "event_type",
        "data",
        "created_at",
    }
    assert isinstance(table.c.data.type, JSONB)
    assert {column.name for column in table.primary_key.columns} == {
        "message_id",
        "sequence_number",
    }
    assert {index.name for index in table.indexes} == {"ix_message_events_session_id"}

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert (
        "sequence_number >= 1"
        in constraints["ck_message_events_sequence_number_positive"]
    )


def test_agent_model_exposes_owner_and_active_version_relationship() -> None:
    table = Agent.__table__

    assert {
        "id",
        "name",
        "owner_principal_id",
        "active_version_id",
        "created_at",
    } == set(table.c.keys())
    assert {index.name for index in table.indexes} == {"ix_agents_owner_principal_id"}
    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }

    assert foreign_key_targets == {"versions.id"}
