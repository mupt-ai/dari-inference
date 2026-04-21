"""drop execution backends, prepared runtime refs, and runtime image columns"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a7f2d3c91b4e"
down_revision = "d637f884547c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # Drop FK-bearing tables first, then parent tables, then stale columns.
    op.drop_index(
        "ix_session_sandboxes_execution_backend_id",
        table_name="session_sandboxes",
    )
    op.drop_index(
        "ix_session_sandboxes_prepared_runtime_ref_id",
        table_name="session_sandboxes",
    )
    op.drop_constraint(
        "fk_session_sandboxes_execution_backend_id_exec_backends",
        "session_sandboxes",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_session_sandboxes_prepared_runtime_ref_id_prepared_runtimes",
        "session_sandboxes",
        type_="foreignkey",
    )
    op.drop_column("session_sandboxes", "prepared_runtime_ref_id")
    op.drop_column("session_sandboxes", "execution_backend_id")

    op.drop_table("prepared_runtime_refs")

    op.drop_index(
        "ix_versions_execution_backend_id",
        table_name="versions",
    )
    op.drop_constraint(
        "fk_versions_execution_backend_id_execution_backends",
        "versions",
        type_="foreignkey",
    )
    op.drop_column("versions", "execution_backend_id")
    op.drop_column("versions", "runtime_image_digest")
    op.drop_column("versions", "runtime_image_ref")

    op.drop_index(
        "ix_execution_backends_organization_id_updated_at",
        table_name="execution_backends",
    )
    op.drop_index(
        "ix_execution_backends_organization_id",
        table_name="execution_backends",
    )
    op.drop_index(
        "ix_execution_backends_created_by_user_id",
        table_name="execution_backends",
    )
    op.drop_index(
        "ix_execution_backends_updated_by_user_id",
        table_name="execution_backends",
    )
    op.drop_table("execution_backends")


def downgrade() -> None:
    """Recreate the dropped schema so earlier migrations can downgrade past this point.

    This does NOT preserve data — any rows that lived in these tables when the
    forward migration ran are gone. The purpose here is to leave the schema in a
    shape the older migrations' own ``downgrade`` steps can still operate on.
    """
    op.create_table(
        "execution_backends",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "provider",
            sa.Enum(
                "E2B",
                "DAYTONA",
                "MODAL",
                name="execution_backend_provider",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "READY", "ERROR", name="execution_backend_status", native_enum=False
            ),
            nullable=False,
        ),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("kms_key_name", sa.Text(), nullable=False),
        sa.Column("config_fingerprint", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.Text(), nullable=False),
        sa.Column("updated_by_user_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_execution_backends_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_execution_backends_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_execution_backends_updated_by_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_execution_backends_updated_by_user_id",
        "execution_backends",
        ["updated_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_execution_backends_created_by_user_id",
        "execution_backends",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_execution_backends_organization_id",
        "execution_backends",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_execution_backends_organization_id_updated_at",
        "execution_backends",
        ["organization_id", "updated_at"],
        unique=False,
    )

    op.add_column("versions", sa.Column("runtime_image_ref", sa.Text(), nullable=True))
    op.add_column(
        "versions", sa.Column("runtime_image_digest", sa.Text(), nullable=True)
    )
    op.add_column(
        "versions", sa.Column("execution_backend_id", sa.Text(), nullable=True)
    )
    op.create_foreign_key(
        "fk_versions_execution_backend_id_execution_backends",
        "versions",
        "execution_backends",
        ["execution_backend_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_versions_execution_backend_id",
        "versions",
        ["execution_backend_id"],
        unique=False,
    )

    op.create_table(
        "prepared_runtime_refs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("execution_backend_id", sa.Text(), nullable=False),
        sa.Column(
            "provider",
            sa.Enum(
                "E2B",
                "DAYTONA",
                "MODAL",
                name="execution_backend_provider",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("runtime_image_ref", sa.Text(), nullable=False),
        sa.Column("prepared_ref", sa.Text(), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_backend_id"],
            ["execution_backends.id"],
            name="fk_prepared_runtime_refs_execution_backend_id_exec_backends",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name="fk_prepared_runtime_refs_version_id_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "version_id",
            "execution_backend_id",
            "provider",
            name="uq_prepared_runtime_refs_version_backend_provider",
        ),
    )
    op.create_index(
        "ix_prepared_runtime_refs_execution_backend_id",
        "prepared_runtime_refs",
        ["execution_backend_id"],
        unique=False,
    )
    op.create_index(
        "ix_prepared_runtime_refs_version_id",
        "prepared_runtime_refs",
        ["version_id"],
        unique=False,
    )

    op.add_column(
        "session_sandboxes",
        sa.Column("execution_backend_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "session_sandboxes",
        sa.Column("prepared_runtime_ref_id", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        "fk_session_sandboxes_prepared_runtime_ref_id_prepared_runtimes",
        "session_sandboxes",
        "prepared_runtime_refs",
        ["prepared_runtime_ref_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_session_sandboxes_execution_backend_id_exec_backends",
        "session_sandboxes",
        "execution_backends",
        ["execution_backend_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_session_sandboxes_prepared_runtime_ref_id",
        "session_sandboxes",
        ["prepared_runtime_ref_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_sandboxes_execution_backend_id",
        "session_sandboxes",
        ["execution_backend_id"],
        unique=False,
    )
