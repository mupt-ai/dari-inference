"""drop link budget use

Dari Link usage limits are now token caps counted from link_usage, so the
per-plan budget charges table goes. No released revision reads it: Dari Link
first ships in the same release as this migration.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a8932823be93"
down_revision = "8a8d991d872c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # Contract with no earlier release: link_budget_use was added by
    # 8a8d991d872c, which no release has carried (v1.0.312 predates Dari Link),
    # so no serving revision reads it.
    op.execute("-- squawk-ignore ban-drop-table")
    op.drop_table("link_budget_use")


def downgrade() -> None:
    """Revert the migration."""
    op.create_table(
        "link_budget_use",
        sa.Column("grant_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("credential_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("window_minutes", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column(
            "resets_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "share",
            sa.DOUBLE_PRECISION(precision=53),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["link_grants.id"],
            name=op.f("fk_link_budget_use_grant_id_link_grants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "grant_id",
            "credential_id",
            "window_minutes",
            "resets_at",
            name=op.f("link_budget_use_pkey"),
        ),
    )
