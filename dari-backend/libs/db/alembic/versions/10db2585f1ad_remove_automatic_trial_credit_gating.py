"""remove automatic trial credit gating"""

from alembic import op
import sqlalchemy as sa

revision = "10db2585f1ad"
down_revision = "24e8be568b52"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Drop the schema used only by automatic trial-credit gating."""
    _drop_diagnostic_views()
    op.drop_index(
        "uq_organization_credit_grants_initial_trial",
        table_name="organization_credit_grants",
    )
    op.drop_index(
        "uq_organization_credit_grants_trial_email_key",
        table_name="organization_credit_grants",
    )
    op.drop_column("organization_credit_grants", "trial_email_key")
    op.drop_index("ix_users_trial_email_key", table_name="users")
    op.drop_column("users", "trial_email_key")
    _create_diagnostic_views()


def downgrade() -> None:
    """Restore the former automatic trial-credit gating schema."""
    _drop_diagnostic_views()
    op.add_column("users", sa.Column("trial_email_key", sa.Text(), nullable=True))
    op.create_index(
        "ix_users_trial_email_key",
        "users",
        ["trial_email_key"],
        unique=False,
    )
    op.add_column(
        "organization_credit_grants",
        sa.Column("trial_email_key", sa.Text(), nullable=True),
    )
    op.create_index(
        "uq_organization_credit_grants_trial_email_key",
        "organization_credit_grants",
        ["trial_email_key"],
        unique=True,
        postgresql_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial' "
            "AND trial_email_key IS NOT NULL"
        ),
        sqlite_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial' "
            "AND trial_email_key IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_organization_credit_grants_initial_trial",
        "organization_credit_grants",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial'"
        ),
        sqlite_where=sa.text("source_type = 'system' AND source_id = 'initial_trial'"),
    )
    _create_diagnostic_views(include_trial_email_key=True)


def _drop_diagnostic_views() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP VIEW diagnostics.users")
    op.execute("DROP VIEW diagnostics.organization_credit_grants")


def _create_diagnostic_views(*, include_trial_email_key: bool = False) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    user_columns = ["id", "supabase_user_id", "email", "display_name"]
    grant_columns = [
        "id",
        "organization_id",
        "amount_usd",
        "grant_kind",
        "source_type",
        "source_id",
    ]
    if include_trial_email_key:
        user_columns.append("trial_email_key")
        grant_columns.append("trial_email_key")
    user_columns.append("created_at")
    grant_columns.extend(
        [
            "note",
            "created_by_user_id",
            "expires_at",
            "created_at",
            "deleted_at",
        ]
    )
    for view_name, columns in {
        "users": user_columns,
        "organization_credit_grants": grant_columns,
    }.items():
        op.execute(
            f"CREATE VIEW diagnostics.{view_name} "
            "WITH (security_barrier = true) AS "
            f"SELECT {', '.join(columns)} FROM public.{view_name}"
        )
    op.execute(
        "GRANT SELECT ON ALL TABLES IN SCHEMA diagnostics "
        "TO agent_host_human_diagnostics_reader"
    )
