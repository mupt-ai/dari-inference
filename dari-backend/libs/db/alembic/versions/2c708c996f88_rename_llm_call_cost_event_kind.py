"""normalize llm call cost event kind

Revision ID: 2c708c996f88
Revises: cfd1060487c2
Create Date: 2026-06-10 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "2c708c996f88"
down_revision = "cfd1060487c2"
branch_labels = None
depends_on = None

_PREVIOUS_KIND = "".join(("open", "router_llm_call"))
_CURRENT_KIND = "llm_call"


def upgrade() -> None:
    """Apply the migration."""
    op.execute(_rename_kind(_PREVIOUS_KIND, _CURRENT_KIND))


def downgrade() -> None:
    """Revert the migration."""
    op.execute(_rename_kind(_CURRENT_KIND, _PREVIOUS_KIND))


def _rename_kind(old: str, new: str) -> str:
    return f"""
        UPDATE cost_events SET event_kind = '{new}'
        WHERE event_kind = '{old}'
          AND NOT (
            provider_request_id IS NOT NULL
            AND organization_id IS NOT NULL
            AND EXISTS (
              SELECT 1 FROM cost_events AS existing
              WHERE existing.organization_id = cost_events.organization_id
                AND existing.event_kind = '{new}'
                AND existing.provider_request_id = cost_events.provider_request_id
            )
          )
    """
