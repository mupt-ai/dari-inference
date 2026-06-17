"""soft delete unsupported model routers

Revision ID: 7c7f8101232c
Revises: 5f1c8a7d9b20
Create Date: 2026-06-17 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "7c7f8101232c"
down_revision = "5f1c8a7d9b20"
branch_labels = None
depends_on = None

_SUPPORTED_PROVIDER_NAMES = "('openai', 'anthropic', 'baseten')"


def upgrade() -> None:
    """Apply the migration."""
    _soft_delete_unsupported_routers()


def downgrade() -> None:
    """Revert the migration."""


def _soft_delete_unsupported_routers() -> None:
    op.execute(
        f"""
        UPDATE model_routers AS router
        SET deleted_at = now(),
            updated_at = now()
        WHERE router.deleted_at IS NULL
            AND (
                NOT EXISTS (
                    SELECT 1
                    FROM model_router_enabled_models AS enabled
                    WHERE enabled.router_id = router.id
                )
                OR EXISTS (
                    SELECT 1
                    FROM jsonb_array_elements_text(router.provider_names) AS provider(name)
                    WHERE provider.name NOT IN {_SUPPORTED_PROVIDER_NAMES}
                )
            )
        """
    )
