"""add router model sources

Each enabled router model gets an ordered list of where it is served from:
"plan" (the user's subscriptions), "reset" (a banked reset when those plans
are out), "key" (the router's saved key for the provider), "managed" (Dari's
key). It replaces the provider subscription flag, the router's subscription
exclusions, and the per-model API fallback, which no code reads after this.

Existing rows are converted once: "plan" when the provider was served by
subscription and the model not excluded; then the router's API credential
for the provider ("key" for a saved-key binding, "managed" for a managed one
or for a router with no bindings at all, which meant managed keys; a custom
model's own key is "key") when the model was not on a plan or fell back to the
API. Subscription-only providers
have no API. New rows default to plan; NOT NULL follows in a later release.

Routers also get reset_min_hours: a banked reset is spent only when the plan
would otherwise stay out this long, or the reset would expire first.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "67c18a172764"
down_revision = "86c3ebc495cf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_router_enabled_models",
        sa.Column(
            "sources",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.execute(
        """
        UPDATE model_router_enabled_models AS m
        SET sources = to_jsonb(array_remove(ARRAY[
            CASE WHEN s.plan THEN 'plan' END,
            CASE WHEN s.api IS NOT NULL AND (NOT s.plan OR m.subscription_api_fallback) THEN s.api END
        ], NULL))
        FROM (
            SELECT
                e.router_id,
                e.model_id,
                COALESCE(b.subscription, false)
                    AND NOT COALESCE(r.subscription_excluded_models @> to_jsonb(e.model_id), false) AS plan,
                CASE
                    WHEN e.provider IN ('opencode-go', 'vercel-token-pass') THEN NULL
                    -- A custom model is served by the key on its own catalog entry.
                    WHEN EXISTS (
                        SELECT 1 FROM routing_model_catalog_entries AS c
                        WHERE c.organization_id = r.organization_id
                            AND c.id = e.model_id
                            AND c.credential_id IS NOT NULL
                    ) THEN 'key'
                    WHEN b.source = 'credential' THEN 'key'
                    WHEN b.source = 'managed' THEN 'managed'
                    WHEN b.source IS NULL
                        AND NOT EXISTS (
                            SELECT 1 FROM model_router_provider_credential_bindings AS x
                            WHERE x.router_id = e.router_id
                        )
                        AND r.provider_names @> to_jsonb(e.provider)
                    THEN 'managed'
                END AS api
            FROM model_router_enabled_models AS e
            JOIN model_routers AS r ON r.id = e.router_id
            LEFT JOIN model_router_provider_credential_bindings AS b
                ON b.router_id = e.router_id AND b.provider = e.provider
        ) AS s
        WHERE m.router_id = s.router_id AND m.model_id = s.model_id AND m.sources IS NULL
        """
    )
    # Rows written while the previous release still serves get the default.
    op.alter_column(
        "model_router_enabled_models",
        "sources",
        server_default=sa.text("'[\"plan\"]'"),
    )
    op.add_column(
        "model_routers",
        sa.Column(
            "reset_min_hours",
            sa.Integer(),
            server_default=sa.text("24"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("model_routers", "reset_min_hours")
    op.drop_column("model_router_enabled_models", "sources")
