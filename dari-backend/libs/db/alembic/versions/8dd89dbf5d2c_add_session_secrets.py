"""add session secrets"""

from alembic import op
import sqlalchemy as sa

revision = "8dd89dbf5d2c"
down_revision = "7bd2e4c9a101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "session_secrets",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("kms_key_name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_session_secrets_session_id_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "session_id",
            "name",
            name="uq_session_secrets_session_id_name",
        ),
    )
    op.create_index(
        op.f("ix_session_secrets_session_id"),
        "session_secrets",
        ["session_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(op.f("ix_session_secrets_session_id"), table_name="session_secrets")
    op.drop_table("session_secrets")
