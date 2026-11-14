"""allow subscription-only router provider bindings"""

from alembic import op

revision = "c4e1d7a2b9f3"
down_revision = "e20fb9537329"
branch_labels = None
depends_on = None

_TABLE = "model_router_provider_credential_bindings"
_REFERENCE = "ck_model_router_provider_credentials_source_reference"
_VALUES = "ck_model_router_provider_credentials_source_values"


def _replace(reference: str, values: str) -> None:
    op.drop_constraint(_REFERENCE, _TABLE, type_="check")
    op.drop_constraint(_VALUES, _TABLE, type_="check")
    op.create_check_constraint(
        _REFERENCE, _TABLE, reference, postgresql_not_valid=True
    )
    op.create_check_constraint(_VALUES, _TABLE, values, postgresql_not_valid=True)
    op.execute(f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_REFERENCE}")
    op.execute(f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_VALUES}")


def upgrade() -> None:
    """Let a provider only a personal subscription serves bind without a key."""
    _replace(
        "(source IN ('managed', 'subscription') AND credential_id IS NULL) OR "
        "(source = 'credential' AND credential_id IS NOT NULL)",
        "source in ('managed', 'credential', 'subscription')",
    )


def downgrade() -> None:
    """Restore managed and credential bindings only."""
    op.execute(f"DELETE FROM {_TABLE} WHERE source = 'subscription'")
    _replace(
        "(source = 'managed' AND credential_id IS NULL) OR "
        "(source = 'credential' AND credential_id IS NOT NULL)",
        "source in ('managed', 'credential')",
    )
