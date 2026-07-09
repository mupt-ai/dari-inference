"""normalize session sandbox provider values"""

from alembic import op


revision = "4e52626875b1"
down_revision = "a8aecb95fca5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        """
        UPDATE session_sandboxes
        SET provider = CASE provider
            WHEN 'E2B' THEN 'e2b'
            WHEN 'MODAL' THEN 'modal'
            ELSE provider
        END
        WHERE provider IN ('E2B', 'MODAL')
        """
    )


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        """
        UPDATE session_sandboxes
        SET provider = CASE provider
            WHEN 'e2b' THEN 'E2B'
            WHEN 'modal' THEN 'MODAL'
            ELSE provider
        END
        WHERE provider IN ('e2b', 'modal')
        """
    )
