"""backfill subscription account emails

Revision ID: 3f7c2a9d1b84
Revises: 1e81cf044186
Create Date: 2026-10-19 20:00:00.000000
"""

from alembic import op

revision = "3f7c2a9d1b84"
down_revision = "1e81cf044186"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # Subscriptions connected before names stored their account email as the
    # label. Copy it to safe_metadata, where reconnects now match accounts; the
    # label stays as the subscription's name until the user renames it.
    op.execute(
        """
        UPDATE organization_credentials
        SET safe_metadata = jsonb_build_object('account_email', label)
        WHERE scope = 'user'
          AND credential_kind = 'oauth'
          AND label LIKE '%@%'
          AND NOT (safe_metadata ? 'account_email')
        """
    )


def downgrade() -> None:
    """Revert the migration."""
    # The copied email is harmless to keep; the label still holds it.
