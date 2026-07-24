"""add trial credit gating schema"""

from alembic import op
import sqlalchemy as sa

revision = "0d952960f21f"
down_revision = "ed439787128a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "organization_credit_grants",
        sa.Column("trial_email_key", sa.Text(), nullable=True),
    )
    op.add_column("users", sa.Column("trial_email_key", sa.Text(), nullable=True))
    # Backfill existing rows so alias accounts created before this deploy
    # still burn their inbox key. Mirrors trial_email_key_for(): lowercase,
    # googlemail.com folds into gmail.com, local part loses +suffix and dots.
    # Grants get the key of their personal org's owner; when historical alias
    # accounts already earned duplicate grants, only the earliest grant per
    # key is stamped so the unique index below can be created. Owners who
    # changed their email before this deploy keep their original inbox
    # unburned — the address that earned those grants was never recorded, so
    # the current email is the best obtainable key.
    if op.get_bind().dialect.name == "postgresql":
        # Defensive: re-tag any historical duplicate initial_trial grants per
        # org (earliest wins) so the per-org unique index cannot fail to
        # build. Balance sums are unaffected; only dedup bookkeeping changes.
        op.execute(
            """
            UPDATE organization_credit_grants g
            SET source_id = 'initial_trial_duplicate'
            WHERE g.source_type = 'system'
              AND g.source_id = 'initial_trial'
              AND EXISTS (
                SELECT 1
                FROM organization_credit_grants earlier
                WHERE earlier.organization_id = g.organization_id
                  AND earlier.source_type = 'system'
                  AND earlier.source_id = 'initial_trial'
                  AND (earlier.created_at, earlier.id) < (g.created_at, g.id)
              )
            """
        )
        op.execute(
            """
            UPDATE users
            SET trial_email_key =
                replace(split_part(split_part(lower(email), '@', 1), '+', 1), '.', '')
                || '@gmail.com'
            WHERE split_part(lower(email), '@', 2) IN ('gmail.com', 'googlemail.com')
              AND replace(
                    split_part(split_part(lower(email), '@', 1), '+', 1), '.', ''
                  ) <> ''
            """
        )
        op.execute(
            """
            UPDATE organization_credit_grants g
            SET trial_email_key = ranked.trial_email_key
            FROM (
                SELECT g2.id,
                       u.trial_email_key,
                       row_number() OVER (
                           PARTITION BY u.trial_email_key
                           ORDER BY g2.created_at, g2.id
                       ) AS rn
                FROM organization_credit_grants g2
                JOIN organizations o ON o.id = g2.organization_id
                JOIN users u ON u.id = o.personal_owner_user_id
                WHERE g2.source_type = 'system'
                  AND g2.source_id = 'initial_trial'
                  AND u.trial_email_key IS NOT NULL
            ) ranked
            WHERE g.id = ranked.id
              AND ranked.rn = 1
            """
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
        op.f("ix_users_trial_email_key"), "users", ["trial_email_key"], unique=False
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(op.f("ix_users_trial_email_key"), table_name="users")
    op.drop_column("users", "trial_email_key")
    op.drop_index(
        "uq_organization_credit_grants_trial_email_key",
        table_name="organization_credit_grants",
        postgresql_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial' "
            "AND trial_email_key IS NOT NULL"
        ),
        sqlite_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial' "
            "AND trial_email_key IS NOT NULL"
        ),
    )
    op.drop_index(
        "uq_organization_credit_grants_initial_trial",
        table_name="organization_credit_grants",
        postgresql_where=sa.text(
            "source_type = 'system' AND source_id = 'initial_trial'"
        ),
        sqlite_where=sa.text("source_type = 'system' AND source_id = 'initial_trial'"),
    )
    op.drop_column("organization_credit_grants", "trial_email_key")
