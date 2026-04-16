"""drop execution backends, prepared runtime refs, and runtime image columns"""

from alembic import op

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
    """Revert the migration."""
    raise NotImplementedError(
        "Dropping the execution_backends / prepared_runtime_refs surface is "
        "irreversible; re-apply the earlier migrations from git history to "
        "restore the schema."
    )
