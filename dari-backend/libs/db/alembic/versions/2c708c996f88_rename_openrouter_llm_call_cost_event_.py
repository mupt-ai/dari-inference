"""rename openrouter_llm_call cost event kind to llm_call

The kind has always covered every provider-side LLM call (OpenRouter,
OpenAI, Anthropic), so the provider-specific name was misleading.

The rename skips rows whose new key would collide with the partial unique
index on (organization_id, event_kind, provider_request_id). No such rows
exist on a normal deploy (the target kind has no rows yet), but it makes
the statement safe to re-run to sweep up rows written by old replicas
during the deploy window, even if a retried provider request was already
billed under the new kind in that window.
"""

from alembic import op

revision = "2c708c996f88"
down_revision = "cfd1060487c2"
branch_labels = None
depends_on = None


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


def upgrade() -> None:
    """Apply the migration."""
    op.execute(_rename_kind("openrouter_llm_call", "llm_call"))


def downgrade() -> None:
    """Revert the migration."""
    op.execute(_rename_kind("llm_call", "openrouter_llm_call"))
