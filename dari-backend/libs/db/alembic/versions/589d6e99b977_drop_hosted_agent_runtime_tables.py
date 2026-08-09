"""Drop hosted-agent runtime tables"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "589d6e99b977"
down_revision = "385d1c489be9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_index(op.f("ix_cost_events_agent_id"), table_name="cost_events")
    op.drop_index(op.f("ix_cost_events_message_id"), table_name="cost_events")
    op.drop_index(op.f("ix_cost_events_session_id"), table_name="cost_events")
    op.drop_index(op.f("ix_cost_events_version_id"), table_name="cost_events")
    op.drop_constraint(
        op.f("fk_cost_events_message_id_messages"), "cost_events", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_cost_events_version_id_versions"), "cost_events", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_cost_events_agent_id_agents"), "cost_events", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_cost_events_session_id_sessions"), "cost_events", type_="foreignkey"
    )
    op.drop_column("cost_events", "agent_id")
    op.drop_column("cost_events", "message_id")
    op.drop_column("cost_events", "version_id")
    op.drop_column("cost_events", "session_id")
    op.drop_column("organizations", "outstanding_message_limit")

    # Break the sessions<->messages and agents<->versions FK cycles before
    # dropping tables.
    op.drop_constraint(
        op.f("fk_sessions_last_message_id_messages"), "sessions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_agents_active_version_id_versions"), "agents", type_="foreignkey"
    )

    op.drop_index(
        op.f("ix_session_batch_items_agent_id"), table_name="session_batch_items"
    )
    op.drop_index(
        op.f("ix_session_batch_items_batch_id"), table_name="session_batch_items"
    )
    op.drop_index(
        op.f("ix_session_batch_items_session_id"), table_name="session_batch_items"
    )
    op.drop_index(
        op.f("ix_session_batch_items_version_id"), table_name="session_batch_items"
    )
    op.drop_table("session_batch_items")
    op.drop_index(
        op.f("ix_session_batches_created_by_user_id"), table_name="session_batches"
    )
    op.drop_index(
        op.f("ix_session_batches_organization_id"), table_name="session_batches"
    )
    op.drop_index(
        op.f("ix_session_batches_organization_id_created_at"),
        table_name="session_batches",
    )
    op.drop_index(
        op.f("ux_session_batches_organization_id_idempotency_key"),
        table_name="session_batches",
        postgresql_where="(idempotency_key IS NOT NULL)",
    )
    op.drop_table("session_batches")
    op.drop_index(op.f("ix_session_events_session_id"), table_name="session_events")
    op.drop_index(
        op.f("ux_session_events_session_id_dedup_key"),
        table_name="session_events",
        postgresql_where="(dedup_key IS NOT NULL)",
    )
    op.drop_table("session_events")
    op.drop_index(op.f("ix_session_secrets_session_id"), table_name="session_secrets")
    op.drop_table("session_secrets")
    op.drop_index(
        op.f("ix_session_sandboxes_session_id"), table_name="session_sandboxes"
    )
    op.drop_index(
        op.f("ix_session_sandboxes_version_id"), table_name="session_sandboxes"
    )
    op.drop_table("session_sandboxes")
    op.drop_table("session_runtime_states")
    op.drop_index(op.f("ix_messages_session_id_created_at"), table_name="messages")
    op.drop_index(
        op.f("ix_messages_status_run_lease_expires_at"), table_name="messages"
    )
    op.drop_index(
        op.f("ux_messages_one_running_per_session"),
        table_name="messages",
        postgresql_where="(status = 'running'::text)",
    )
    op.drop_table("messages")
    op.drop_index(op.f("ix_sessions_agent_id"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_created_by_user_id"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_last_message_id"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_organization_id"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_organization_id_name"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_storage_binding_id"), table_name="sessions")
    op.drop_index(op.f("ix_sessions_version_id"), table_name="sessions")
    op.drop_table("sessions")
    op.drop_index(
        op.f("ix_storage_bindings_created_by_user_id"), table_name="storage_bindings"
    )
    op.drop_index(
        op.f("ix_storage_bindings_organization_id"), table_name="storage_bindings"
    )
    op.drop_index(
        op.f("ix_storage_bindings_organization_id_updated_at"),
        table_name="storage_bindings",
    )
    op.drop_index(
        op.f("ix_storage_bindings_updated_by_user_id"), table_name="storage_bindings"
    )
    op.drop_table("storage_bindings")
    op.drop_table("agent_webhooks")
    op.drop_index(op.f("ix_versions_agent_id"), table_name="versions")
    op.drop_index(op.f("ix_versions_created_by_api_key_id"), table_name="versions")
    op.drop_index(op.f("ix_versions_source_snapshot_id"), table_name="versions")
    op.drop_table("versions")
    op.drop_index(op.f("ix_agents_organization_id"), table_name="agents")
    op.drop_index(op.f("ix_agents_organization_name_normalized"), table_name="agents")
    op.drop_table("agents")
    op.drop_index(
        op.f("ix_source_snapshots_created_by_api_key_id"), table_name="source_snapshots"
    )
    op.drop_index(
        op.f("ix_source_snapshots_organization_id"), table_name="source_snapshots"
    )
    op.drop_index(op.f("ix_source_snapshots_status"), table_name="source_snapshots")
    op.drop_table("source_snapshots")
    op.drop_index(op.f("ix_files_created_by_principal_id"), table_name="files")
    op.drop_table("files")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "organizations",
        sa.Column(
            "outstanding_message_limit",
            sa.INTEGER(),
            server_default=sa.text("3"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.create_table(
        "files",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("filename", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("size_bytes", sa.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("content_type", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("storage_key", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("bucket", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_by_principal_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.CheckConstraint(
            "size_bytes >= 0", name=op.f("ck_files_size_bytes_non_negative")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("files_pkey")),
    )
    op.create_index(
        op.f("ix_files_created_by_principal_id"),
        "files",
        ["created_by_principal_id"],
        unique=False,
    )
    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("status", sa.VARCHAR(length=14), autoincrement=False, nullable=False),
        sa.Column(
            "storage_provider",
            sa.VARCHAR(length=3),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("bucket", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("object_key", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "archive_format", sa.VARCHAR(length=6), autoincrement=False, nullable=False
        ),
        sa.Column("size_bytes", sa.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("archive_sha256", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("origin", sa.VARCHAR(length=9), autoincrement=False, nullable=False),
        sa.Column("git_commit_sha", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("git_ref", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("git_dirty", sa.BOOLEAN(), autoincrement=False, nullable=True),
        sa.Column("ci_provider", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("ci_run_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("ci_run_url", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("failure_reason", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "uploaded_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "verified_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "created_by_api_key_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "publish_lease_expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_api_key_id"],
            ["organization_api_keys.id"],
            name=op.f(
                "fk_source_snapshots_created_by_api_key_id_organization_api_keys"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_source_snapshots_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("source_snapshots_pkey")),
        sa.UniqueConstraint(
            "object_key",
            name=op.f("source_snapshots_object_key_key"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_source_snapshots_status"), "source_snapshots", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_source_snapshots_organization_id"),
        "source_snapshots",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_snapshots_created_by_api_key_id"),
        "source_snapshots",
        ["created_by_api_key_id"],
        unique=False,
    )
    op.create_table(
        "agents",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("active_version_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "deleted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "publish_status",
            sa.TEXT(),
            server_default=sa.text("'ready'::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "publish_failure_reason", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column("name_normalized", sa.TEXT(), autoincrement=False, nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_agents_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("agents_pkey")),
    )
    op.create_index(
        op.f("ix_agents_organization_name_normalized"),
        "agents",
        ["organization_id", "name_normalized"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agents_organization_id"), "agents", ["organization_id"], unique=False
    )
    op.create_table(
        "versions",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("agent_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "manifest_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("source_bundle_key", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "source_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("source_snapshot_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "runtime_metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "created_by_api_key_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_versions_agent_id_agents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_api_key_id"],
            ["organization_api_keys.id"],
            name=op.f("fk_versions_created_by_api_key_id_organization_api_keys"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_snapshot_id"],
            ["source_snapshots.id"],
            name=op.f("fk_versions_source_snapshot_id_source_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("versions_pkey")),
    )
    op.create_index(
        op.f("ix_versions_source_snapshot_id"),
        "versions",
        ["source_snapshot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_versions_created_by_api_key_id"),
        "versions",
        ["created_by_api_key_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_versions_agent_id"), "versions", ["agent_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_agents_active_version_id_versions"),
        "agents",
        "versions",
        ["active_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "agent_webhooks",
        sa.Column("agent_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("webhook_url", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "signing_secret_ciphertext", sa.TEXT(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "signing_secret_key_name", sa.TEXT(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "event_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[\"tool.call_requested\"]'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_agent_webhooks_agent_id_agents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("agent_id", name=op.f("agent_webhooks_pkey")),
    )
    op.create_table(
        "storage_bindings",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "provider", sa.VARCHAR(length=3), autoincrement=False, nullable=False
        ),
        sa.Column("bucket", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("base_prefix", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "service_account_key_credential_name",
            sa.TEXT(),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("updated_by_user_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "deleted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.CheckConstraint(
            "base_prefix <> ''::text",
            name=op.f("ck_storage_bindings_base_prefix_non_empty"),
        ),
        sa.CheckConstraint(
            "bucket <> ''::text", name=op.f("ck_storage_bindings_bucket_non_empty")
        ),
        sa.CheckConstraint(
            "name <> ''::text", name=op.f("ck_storage_bindings_name_non_empty")
        ),
        sa.CheckConstraint(
            "service_account_key_credential_name <> ''::text",
            name=op.f("ck_storage_bindings_sa_key_credential_non_empty"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_storage_bindings_created_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_storage_bindings_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name=op.f("fk_storage_bindings_updated_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("storage_bindings_pkey")),
        sa.UniqueConstraint(
            "organization_id",
            "name",
            name=op.f("uq_storage_bindings_organization_id_name"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_storage_bindings_updated_by_user_id"),
        "storage_bindings",
        ["updated_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_storage_bindings_organization_id_updated_at"),
        "storage_bindings",
        ["organization_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_storage_bindings_organization_id"),
        "storage_bindings",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_storage_bindings_created_by_user_id"),
        "storage_bindings",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("agent_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("version_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("last_message_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("last_message_status", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "status",
            sa.TEXT(),
            server_default=sa.text("'idle'::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("storage_binding_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("created_by_user_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "internet_access",
            sa.BOOLEAN(),
            server_default=sa.text("false"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("llm_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.CheckConstraint(
            "last_message_status IS NULL OR (last_message_status = ANY (ARRAY['queued'::text, 'running'::text, 'waiting_for_tool'::text, 'completed'::text, 'failed'::text]))",
            name=op.f("ck_sessions_last_message_status_valid"),
        ),
        sa.CheckConstraint(
            "name IS NULL OR name <> ''::text", name=op.f("ck_sessions_name_non_empty")
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['idle'::text, 'running'::text, 'terminated'::text])",
            name=op.f("ck_sessions_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_sessions_agent_id_agents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_sessions_created_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_sessions_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["storage_binding_id"],
            ["storage_bindings.id"],
            name=op.f("fk_sessions_storage_binding_id_storage_bindings"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_sessions_version_id_versions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("sessions_pkey")),
    )
    op.create_index(
        op.f("ix_sessions_version_id"), "sessions", ["version_id"], unique=False
    )
    op.create_index(
        op.f("ix_sessions_storage_binding_id"),
        "sessions",
        ["storage_binding_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sessions_organization_id_name"),
        "sessions",
        ["organization_id", "name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sessions_organization_id"),
        "sessions",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sessions_last_message_id"),
        "sessions",
        ["last_message_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sessions_created_by_user_id"),
        "sessions",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sessions_agent_id"), "sessions", ["agent_id"], unique=False
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "parts",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("status", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "attempt",
            sa.INTEGER(),
            server_default=sa.text("1"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "output",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "completed_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("sequence_number", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column("run_lease_owner", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "run_lease_expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['queued'::text, 'running'::text, 'waiting_for_tool'::text, 'completed'::text, 'failed'::text])",
            name=op.f("ck_messages_status_valid"),
        ),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_messages_attempt_positive")),
        sa.CheckConstraint(
            "sequence_number >= 1", name=op.f("ck_messages_sequence_number_positive")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_messages_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("messages_pkey")),
        sa.UniqueConstraint(
            "session_id",
            "sequence_number",
            name=op.f("uq_messages_session_id_sequence_number"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ux_messages_one_running_per_session"),
        "messages",
        ["session_id"],
        unique=True,
        postgresql_where="(status = 'running'::text)",
    )
    op.create_index(
        op.f("ix_messages_status_run_lease_expires_at"),
        "messages",
        ["status", "run_lease_expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_messages_session_id_created_at"),
        "messages",
        ["session_id", "created_at"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_sessions_last_message_id_messages"),
        "sessions",
        "messages",
        ["last_message_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "session_events",
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("sequence_number", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column("message_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("event_type", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "data",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("source", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("actor_type", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("actor_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("dedup_key", sa.TEXT(), autoincrement=False, nullable=True),
        sa.CheckConstraint(
            "sequence_number >= 1",
            name=op.f("ck_session_events_sequence_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_session_events_message_id_messages"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_session_events_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("session_events_pkey")),
        sa.UniqueConstraint(
            "session_id",
            "sequence_number",
            name=op.f("uq_session_events_session_id_sequence_number"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ux_session_events_session_id_dedup_key"),
        "session_events",
        ["session_id", "dedup_key"],
        unique=True,
        postgresql_where="(dedup_key IS NOT NULL)",
    )
    op.create_index(
        op.f("ix_session_events_session_id"),
        "session_events",
        ["session_id"],
        unique=False,
    )
    op.create_table(
        "session_secrets",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("ciphertext", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("kms_key_name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_session_secrets_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("session_secrets_pkey")),
        sa.UniqueConstraint(
            "session_id",
            "name",
            name=op.f("uq_session_secrets_session_id_name"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_session_secrets_session_id"),
        "session_secrets",
        ["session_id"],
        unique=False,
    )
    op.create_table(
        "session_sandboxes",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("version_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "provider", sa.VARCHAR(length=7), autoincrement=False, nullable=False
        ),
        sa.Column("status", sa.VARCHAR(length=7), autoincrement=False, nullable=False),
        sa.Column(
            "provider_handle_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "closed_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=True),
        sa.CheckConstraint(
            "status::text = ANY (ARRAY['active'::character varying, 'stopped'::character varying, 'closed'::character varying, 'error'::character varying]::text[])",
            name=op.f("ck_session_sandboxes_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_session_sandboxes_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_session_sandboxes_version_id_versions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("session_sandboxes_pkey")),
    )
    op.create_index(
        op.f("ix_session_sandboxes_version_id"),
        "session_sandboxes",
        ["version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_sandboxes_session_id"),
        "session_sandboxes",
        ["session_id"],
        unique=True,
    )
    op.create_table(
        "session_runtime_states",
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("harness_kind", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("state_bucket", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("state_object_key", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "state_schema_version",
            sa.INTEGER(),
            server_default=sa.text("1"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "state_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.CheckConstraint(
            "harness_kind <> ''::text",
            name=op.f("ck_session_runtime_states_harness_kind_non_empty"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_session_runtime_states_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("session_id", name=op.f("session_runtime_states_pkey")),
    )
    op.create_table(
        "session_batches",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("idempotency_key", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("status", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("created_by_user_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text, 'partial_failed'::text])",
            name=op.f("ck_session_batches_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_session_batches_created_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_session_batches_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("session_batches_pkey")),
    )
    op.create_index(
        op.f("ux_session_batches_organization_id_idempotency_key"),
        "session_batches",
        ["organization_id", "idempotency_key"],
        unique=True,
        postgresql_where="(idempotency_key IS NOT NULL)",
    )
    op.create_index(
        op.f("ix_session_batches_organization_id_created_at"),
        "session_batches",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_batches_organization_id"),
        "session_batches",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_batches_created_by_user_id"),
        "session_batches",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_table(
        "session_batch_items",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("batch_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("item_index", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("agent_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("version_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("llm_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("status", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("error", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text, 'partial_failed'::text])",
            name=op.f("ck_session_batch_items_status_valid"),
        ),
        sa.CheckConstraint(
            "item_index >= 0",
            name=op.f("ck_session_batch_items_item_index_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["session_batches.id"],
            name=op.f("fk_session_batch_items_batch_id_session_batches"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_session_batch_items_session_id_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("session_batch_items_pkey")),
        sa.UniqueConstraint(
            "batch_id",
            "item_index",
            name=op.f("uq_session_batch_items_batch_id_item_index"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
        sa.UniqueConstraint(
            "batch_id",
            "session_id",
            name=op.f("uq_session_batch_items_batch_id_session_id"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_session_batch_items_version_id"),
        "session_batch_items",
        ["version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_batch_items_session_id"),
        "session_batch_items",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_batch_items_batch_id"),
        "session_batch_items",
        ["batch_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_batch_items_agent_id"),
        "session_batch_items",
        ["agent_id"],
        unique=False,
    )
    op.add_column(
        "cost_events",
        sa.Column("session_id", sa.TEXT(), autoincrement=False, nullable=True),
    )
    op.add_column(
        "cost_events",
        sa.Column("version_id", sa.TEXT(), autoincrement=False, nullable=True),
    )
    op.add_column(
        "cost_events",
        sa.Column("message_id", sa.TEXT(), autoincrement=False, nullable=True),
    )
    op.add_column(
        "cost_events",
        sa.Column("agent_id", sa.TEXT(), autoincrement=False, nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_cost_events_session_id_sessions"),
        "cost_events",
        "sessions",
        ["session_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_cost_events_agent_id_agents"),
        "cost_events",
        "agents",
        ["agent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_cost_events_version_id_versions"),
        "cost_events",
        "versions",
        ["version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_cost_events_message_id_messages"),
        "cost_events",
        "messages",
        ["message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_cost_events_version_id"), "cost_events", ["version_id"], unique=False
    )
    op.create_index(
        op.f("ix_cost_events_session_id"), "cost_events", ["session_id"], unique=False
    )
    op.create_index(
        op.f("ix_cost_events_message_id"), "cost_events", ["message_id"], unique=False
    )
    op.create_index(
        op.f("ix_cost_events_agent_id"), "cost_events", ["agent_id"], unique=False
    )
