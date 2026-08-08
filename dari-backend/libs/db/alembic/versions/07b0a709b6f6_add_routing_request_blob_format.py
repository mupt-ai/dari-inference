"""add routing request blob format"""

import sqlalchemy as sa
from alembic import op

revision = "07b0a709b6f6"
down_revision = "385d1c489be9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_requests",
        sa.Column(
            "request_blob_format",
            sa.Text(),
            nullable=True,
            server_default=sa.text("'chat_projection_v1'"),
        ),
    )
    op.execute(
        "UPDATE routing_requests "
        "SET request_blob_format = 'chat_projection_v1' "
        "WHERE request_blob_key IS NOT NULL"
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_requests", "request_blob_format")
