"""add link endpoints and spend limits"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "185607f7111a"
down_revision = "bda0e09260a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "link_grants",
        sa.Column(
            "credential_limits",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.add_column("link_grants", sa.Column("name", sa.Text(), nullable=True))
    op.add_column(
        "link_usage",
        sa.Column("cost_usd", sa.Numeric(precision=20, scale=10), nullable=True),
    )
    op.add_column("link_usage", sa.Column("credential_id", sa.Text(), nullable=True))
    # A personal endpoint's key is a token kind of its own. Autogenerate does
    # not compare check constraints, so this loosening is written out.
    op.drop_constraint("ck_link_tokens_kind_valid", "link_tokens", type_="check")
    op.create_check_constraint(
        "ck_link_tokens_kind_valid",
        "link_tokens",
        "kind in ('access', 'refresh', 'child', 'key')",
        postgresql_not_valid=True,
    )
    op.execute("ALTER TABLE link_tokens VALIDATE CONSTRAINT ck_link_tokens_kind_valid")


def downgrade() -> None:
    """Revert the migration."""
    op.execute("DELETE FROM link_tokens WHERE kind = 'key'")
    op.drop_constraint("ck_link_tokens_kind_valid", "link_tokens", type_="check")
    op.create_check_constraint(
        "ck_link_tokens_kind_valid",
        "link_tokens",
        "kind in ('access', 'refresh', 'child')",
    )
    op.drop_column("link_usage", "credential_id")
    op.drop_column("link_usage", "cost_usd")
    op.drop_column("link_grants", "name")
    op.drop_column("link_grants", "credential_limits")
