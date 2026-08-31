"""grant human diagnostics reader to IAM group"""

from alembic import op

revision = "f8b4e2c19d67"
down_revision = "75a7a4d167d1"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"
DATABASE_READERS_GROUP = "production-db-readers@mupt.ai"


def upgrade() -> None:
    """Grant diagnostics access after Terraform creates the IAM group user."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}'
            ) AND EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{DATABASE_READERS_GROUP}'
            ) THEN
                EXECUTE 'GRANT {READER_ROLE} TO "{DATABASE_READERS_GROUP}"';
            END IF;
        END
        $migration$;
        """
    )


def downgrade() -> None:
    """Remove the follow-up IAM group membership when both roles exist."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}'
            ) AND EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{DATABASE_READERS_GROUP}'
            ) THEN
                EXECUTE 'REVOKE {READER_ROLE} FROM "{DATABASE_READERS_GROUP}"';
            END IF;
        END
        $migration$;
        """
    )
