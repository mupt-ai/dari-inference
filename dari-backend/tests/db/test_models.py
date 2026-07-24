from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

from agent_host.db import (
    Agent,
    File,
    MESSAGE_STATUS_VALUES,
    Message,
    ModelRouter,
    ModelRouterEnabledModel,
    Organization,
    OrganizationApiKey,
    OrganizationBillingSubscription,
    OrganizationCredential,
    OrganizationCreditGrant,
    OrganizationInvitation,
    OrganizationMembership,
    RoutingModelCatalogEntry,
    RoutingRequest,
    Session,
    SessionEvent,
    SessionRuntimeState,
    SessionSandbox,
    SessionSecret,
    StorageBinding,
    SourceSnapshot,
    User,
    Version,
    metadata,
)
from agent_host.domain import ExecutionBackendProvider, MessageStatus


def test_models_are_registered_with_metadata() -> None:
    assert Agent.__table__ is metadata.tables["agents"]
    assert File.__table__ is metadata.tables["files"]
    assert Message.__table__ is metadata.tables["messages"]
    assert Organization.__table__ is metadata.tables["organizations"]
    assert OrganizationApiKey.__table__ is metadata.tables["organization_api_keys"]
    assert (
        OrganizationBillingSubscription.__table__
        is metadata.tables["organization_billing_subscriptions"]
    )
    assert (
        OrganizationCredential.__table__ is metadata.tables["organization_credentials"]
    )
    assert (
        OrganizationCreditGrant.__table__
        is metadata.tables["organization_credit_grants"]
    )
    assert (
        OrganizationInvitation.__table__ is metadata.tables["organization_invitations"]
    )
    assert (
        OrganizationMembership.__table__ is metadata.tables["organization_memberships"]
    )
    assert ModelRouter.__table__ is metadata.tables["model_routers"]
    assert (
        ModelRouterEnabledModel.__table__
        is metadata.tables["model_router_enabled_models"]
    )
    assert (
        RoutingModelCatalogEntry.__table__
        is metadata.tables["routing_model_catalog_entries"]
    )
    assert RoutingRequest.__table__ is metadata.tables["routing_requests"]
    assert Session.__table__ is metadata.tables["sessions"]
    assert SessionEvent.__table__ is metadata.tables["session_events"]
    assert SessionRuntimeState.__table__ is metadata.tables["session_runtime_states"]
    assert SessionSecret.__table__ is metadata.tables["session_secrets"]
    assert StorageBinding.__table__ is metadata.tables["storage_bindings"]
    assert SourceSnapshot.__table__ is metadata.tables["source_snapshots"]
    assert User.__table__ is metadata.tables["users"]
    assert Version.__table__ is metadata.tables["versions"]


def test_message_status_values_are_stable() -> None:
    assert tuple(status.value for status in MessageStatus) == MESSAGE_STATUS_VALUES


def test_routing_requests_track_api_key_and_historical_user_attribution() -> None:
    table = RoutingRequest.__table__

    assert {"api_key_id", "attributed_user_id"} <= set(table.c.keys())
    assert {
        "ix_routing_requests_api_key_id_created_at",
        "ix_routing_requests_org_attributed_user_created_at",
    } <= {index.name for index in table.indexes}
    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }
    assert "organization_api_keys.id" in foreign_key_targets
    assert "users.id" in foreign_key_targets


def test_api_key_attribution_requires_current_organization_membership() -> None:
    table = OrganizationApiKey.__table__
    attribution_constraint = next(
        constraint
        for constraint in table.foreign_key_constraints
        if constraint.name == "fk_organization_api_keys_attribution_membership"
    )

    assert [element.parent.name for element in attribution_constraint.elements] == [
        "organization_id",
        "attributed_to_user_id",
    ]
    assert [element.target_fullname for element in attribution_constraint.elements] == [
        "organization_memberships.organization_id",
        "organization_memberships.user_id",
    ]
    assert attribution_constraint.ondelete == "RESTRICT"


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
        "created_by_api_key_id",
        "created_at",
    } <= set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_versions_agent_id",
        "ix_versions_created_by_api_key_id",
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

    assert foreign_key_targets == {
        "agents.id",
        "organization_api_keys.id",
        "source_snapshots.id",
    }


def test_source_snapshot_table_has_expected_indexes() -> None:
    table = SourceSnapshot.__table__

    assert {
        "id",
        "status",
        "organization_id",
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
        "created_by_api_key_id",
        "failure_reason",
        "created_at",
        "uploaded_at",
        "verified_at",
        "publish_lease_expires_at",
    } == set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_source_snapshots_created_by_api_key_id",
        "ix_source_snapshots_organization_id",
        "ix_source_snapshots_status",
    }


def test_session_model_tracks_last_message_summary() -> None:
    table = Session.__table__

    assert {
        "organization_id",
        "agent_id",
        "version_id",
        "last_message_id",
        "last_message_status",
    } <= set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_sessions_agent_id",
        "ix_sessions_created_by_user_id",
        "ix_sessions_last_message_id",
        "ix_sessions_organization_id",
        "ix_sessions_organization_id_name",
        "ix_sessions_storage_binding_id",
        "ix_sessions_version_id",
    }

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "ck_sessions_last_message_status_valid" in constraints
    assert "queued" in constraints["ck_sessions_last_message_status_valid"]
    assert "ck_sessions_name_non_empty" in constraints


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
    indexes = {index.name: index for index in table.indexes}
    assert set(indexes) == {
        "ix_messages_session_id_created_at",
        "ix_messages_status_run_lease_expires_at",
        "ux_messages_one_running_per_session",
    }
    assert indexes["ux_messages_one_running_per_session"].unique is True
    assert {
        constraint.name
        for constraint in table.constraints
        if getattr(constraint, "name", None)
    } >= {"uq_messages_session_id_sequence_number"}


def test_session_sandbox_provider_uses_deployed_varchar_width_and_values() -> None:
    provider_type = SessionSandbox.__table__.c.provider.type

    assert provider_type.enums == [
        provider.value for provider in ExecutionBackendProvider
    ]
    assert provider_type.length == 7

    dialect = postgresql.dialect()
    bind_processor = provider_type.bind_processor(dialect)
    result_processor = provider_type.result_processor(dialect, None)
    assert bind_processor is not None
    assert result_processor is not None
    assert bind_processor(ExecutionBackendProvider.E2B) == "e2b"
    assert result_processor("e2b") is ExecutionBackendProvider.E2B


def test_session_runtime_state_model_tracks_object_store_refs() -> None:
    table = SessionRuntimeState.__table__

    assert set(table.c.keys()) == {
        "session_id",
        "harness_kind",
        "state_bucket",
        "state_object_key",
        "state_schema_version",
        "state_json",
        "updated_at",
    }
    assert {index.name for index in table.indexes} == set()

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert (
        "harness_kind <> ''"
        in constraints["ck_session_runtime_states_harness_kind_non_empty"]
    )


def test_session_secret_model_tracks_encrypted_runtime_values() -> None:
    table = SessionSecret.__table__

    assert set(table.c.keys()) == {
        "id",
        "session_id",
        "name",
        "ciphertext",
        "kms_key_name",
        "created_at",
    }
    assert {index.name for index in table.indexes} == {"ix_session_secrets_session_id"}
    assert {
        constraint.name
        for constraint in table.constraints
        if getattr(constraint, "name", None)
    } >= {
        "fk_session_secrets_session_id_sessions",
        "uq_session_secrets_session_id_name",
    }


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


def test_session_event_model_tracks_unified_ledger_events() -> None:
    table = SessionEvent.__table__

    assert set(table.c.keys()) == {
        "id",
        "session_id",
        "sequence_number",
        "message_id",
        "event_type",
        "source",
        "actor_type",
        "actor_id",
        "dedup_key",
        "data",
        "created_at",
    }
    assert isinstance(table.c.data.type, JSONB)
    assert {column.name for column in table.primary_key.columns} == {"id"}
    assert {
        "ix_session_events_session_id",
        "ux_session_events_session_id_dedup_key",
    } <= {index.name for index in table.indexes}

    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert (
        "sequence_number >= 1"
        in constraints["ck_session_events_sequence_number_positive"]
    )


def test_agent_model_exposes_organization_and_active_version_relationship() -> None:
    table = Agent.__table__

    assert {
        "id",
        "name",
        "organization_id",
        "name_normalized",
        "active_version_id",
        "created_at",
        "deleted_at",
        "publish_status",
        "publish_failure_reason",
    } == set(table.c.keys())
    assert {index.name for index in table.indexes} == {
        "ix_agents_organization_id",
        "ix_agents_organization_name_normalized",
    }
    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }

    assert foreign_key_targets == {"organizations.id", "versions.id"}


def test_organization_tables_track_memberships_invitations_and_api_keys() -> None:
    organization_table = Organization.__table__
    membership_table = OrganizationMembership.__table__
    invitation_table = OrganizationInvitation.__table__
    api_key_table = OrganizationApiKey.__table__
    credential_table = OrganizationCredential.__table__
    credit_grant_table = OrganizationCreditGrant.__table__
    user_table = User.__table__

    assert {
        "id",
        "supabase_user_id",
        "email",
        "display_name",
        "trial_email_key",
        "created_at",
    } == set(user_table.c.keys())
    assert {index.name for index in user_table.indexes} == {
        "ix_users_email",
        "ix_users_trial_email_key",
    }
    assert user_table.c.supabase_user_id.unique is True

    assert {
        "id",
        "name",
        "slug",
        "created_by_user_id",
        "personal_owner_user_id",
        "created_at",
        "deleted_at",
        "outstanding_message_limit",
    } == set(organization_table.c.keys())
    assert {
        "ix_organizations_created_by_user_id",
        "ix_organizations_slug",
    } <= {index.name for index in organization_table.indexes}

    assert {"organization_id", "user_id", "role", "created_at"} == set(
        membership_table.c.keys()
    )

    assert {
        "id",
        "organization_id",
        "email",
        "role",
        "invited_by_user_id",
        "created_at",
        "accepted_at",
        "revoked_at",
    } == set(invitation_table.c.keys())
    assert {index.name for index in invitation_table.indexes} == {
        "ix_organization_invitations_invited_by_user_id",
        "ix_organization_invitations_organization_id",
        "ix_organization_invitations_organization_id_email",
    }

    assert {
        "id",
        "organization_id",
        "label",
        "key_prefix",
        "key_hash",
        "key_kind",
        "created_by_user_id",
        "created_for_user_id",
        "attributed_to_user_id",
        "device_name",
        "last_used_at",
        "expires_at",
        "revoked_at",
        "created_at",
        "key_type",
    } == set(api_key_table.c.keys())
    assert {
        "ix_organization_api_keys_created_by_user_id",
        "ix_organization_api_keys_created_for_user_id",
        "ix_organization_api_keys_attributed_to_user_id",
        "ix_organization_api_keys_organization_id",
        "ix_organization_api_keys_organization_id_created_at",
    } <= {index.name for index in api_key_table.indexes}
    api_key_constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in api_key_table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    key_type_check = api_key_constraints["ck_organization_api_keys_key_type_valid"]
    assert "management" in key_type_check
    assert "routing" in key_type_check
    assert "full_access" not in key_type_check
    identity_check = api_key_constraints[
        "ck_organization_api_keys_user_identity_exclusive"
    ]
    assert "created_for_user_id IS NULL" in identity_check
    assert "attributed_to_user_id IS NULL" in identity_check
    assert {
        "id",
        "organization_id",
        "amount_usd",
        "grant_kind",
        "source_type",
        "source_id",
        "trial_email_key",
        "note",
        "created_by_user_id",
        "expires_at",
        "created_at",
        "deleted_at",
    } == set(credit_grant_table.c.keys())
    assert {
        "ix_organization_credit_grants_created_by_user_id",
        "ix_organization_credit_grants_organization_id",
        "ix_organization_credit_grants_organization_id_expires_at",
        "uq_organization_credit_grants_stripe_checkout_session",
        "uq_organization_credit_grants_stripe_invoice",
    } <= {index.name for index in credit_grant_table.indexes}
    assert {
        constraint.name
        for constraint in credit_grant_table.constraints
        if getattr(constraint, "name", None)
    } >= {
        "ck_organization_credit_grants_amount_positive",
        "ck_organization_credit_grants_grant_kind_non_empty",
    }

    assert {
        "id",
        "organization_id",
        "owner_user_id",
        "scope",
        "name",
        "credential_kind",
        "oauth_provider",
        "ciphertext",
        "kms_key_name",
        "value_fingerprint",
        "created_by_user_id",
        "updated_by_user_id",
        "created_at",
        "updated_at",
        "last_used_at",
        "deleted_at",
    } == set(credential_table.c.keys())
    assert {
        "ix_organization_credentials_created_by_user_id",
        "ix_organization_credentials_organization_id",
        "ix_organization_credentials_organization_id_updated_at",
        "ix_organization_credentials_owner_user_id",
        "ix_organization_credentials_owner_user_id_updated_at",
        "ix_organization_credentials_updated_by_user_id",
        "uq_organization_credentials_organization_name",
        "uq_organization_credentials_user_name",
    } <= {index.name for index in credential_table.indexes}
    assert {
        constraint.name
        for constraint in credential_table.constraints
        if getattr(constraint, "name", None)
    } >= {"ck_organization_credentials_scope_owner"}
