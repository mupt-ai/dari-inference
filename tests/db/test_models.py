from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB

from agent_host.db import (
    Agent,
    File,
    MESSAGE_STATUS_VALUES,
    Message,
    MessageStatus,
    Session,
    Version,
)


def test_message_status_values_are_stable() -> None:
    assert tuple(status.value for status in MessageStatus) == MESSAGE_STATUS_VALUES


def test_version_model_tracks_manifest_and_source_bundle() -> None:
    table = Version.__table__

    assert {
        "id",
        "agent_id",
        "manifest_json",
        "source_bundle_key",
        "source_metadata",
        "created_at",
    } <= set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_versions_agent_id",
    }
    assert isinstance(table.c.manifest_json.type, JSONB)
    assert isinstance(table.c.source_metadata.type, JSONB)

    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }

    assert foreign_key_targets == {"agents.id"}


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
    assert {index.name for index in table.indexes} == {
        "ix_messages_session_id_created_at"
    }


def test_file_model_tracks_uploaded_file_metadata() -> None:
    table = File.__table__

    assert set(table.c.keys()) == {
        "id",
        "filename",
        "size_bytes",
        "content_type",
        "storage_key",
        "created_at",
    }

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "size_bytes >= 0" in constraints["ck_files_size_bytes_non_negative"]


def test_agent_model_exposes_active_version_relationship() -> None:
    table = Agent.__table__

    assert {"id", "name", "active_version_id", "created_at"} == set(table.c.keys())
    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }

    assert foreign_key_targets == {"versions.id"}
