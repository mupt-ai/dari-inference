"""allow dreamer api keys

Revision ID: 77b2843689c5
Revises: 88b7b6d7d298

Widens the key_type check to admit dreamer keys. Only loosens: every row the
previous revision writes still passes, and it never writes 'dreamer'.
"""

from alembic import op


revision = "77b2843689c5"
down_revision = "88b7b6d7d298"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_organization_api_keys_key_type_valid"
TABLE = "organization_api_keys"


def _replace_check(allowed: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # NOT VALID then VALIDATE: the scan runs without blocking writes.
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {CONSTRAINT}")
        op.execute(
            f"ALTER TABLE {TABLE} ADD CONSTRAINT {CONSTRAINT} CHECK (key_type in ({allowed})) NOT VALID"
        )
        op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CONSTRAINT}")
        return
    with op.batch_alter_table(TABLE) as batch_op:
        batch_op.drop_constraint(CONSTRAINT, type_="check")
        batch_op.create_check_constraint(CONSTRAINT, f"key_type in ({allowed})")


def upgrade() -> None:
    """Apply the migration."""
    _replace_check("'management', 'routing', 'dreamer'")


def downgrade() -> None:
    """Revert the migration."""
    # Requests keep pointing at their key, so dreamer keys stay as revoked
    # routing keys rather than being deleted.
    op.execute(
        f"UPDATE {TABLE} SET key_type = 'routing', revoked_at = COALESCE(revoked_at, CURRENT_TIMESTAMP) "
        "WHERE key_type = 'dreamer'"
    )
    _replace_check("'management', 'routing'")
