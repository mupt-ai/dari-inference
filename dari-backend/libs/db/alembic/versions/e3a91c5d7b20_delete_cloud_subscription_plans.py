"""delete cloud subscription plans

Dari no longer holds subscription plans on its cloud: Claude, ChatGPT, Grok,
Meta Muse, OpenCode Go and Vercel Token Pass connect only on the user's
computer. Delete the stored plans, after the router rows that point at them.
Local plans (local_subscriptions) stay.

Release sequence: v1.0.394 and v1.0.396 stopped connecting and serving these
plans; this contract migration ships after v1.0.396 is serving in prod.
"""

from alembic import op

revision = "e3a91c5d7b20"
down_revision = "b7d2c4e9f1a3"
branch_labels = None
depends_on = None

_PLANS = (
    "SELECT id FROM organization_credentials WHERE credential_kind = 'oauth' "
    "AND oauth_provider IN ('anthropic_claude_code', 'openai_codex', 'xai_grok', "
    "'meta_muse', 'opencode_go', 'vercel_token_pass')"
)


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        f"DELETE FROM model_router_provider_credential_bindings "
        f"WHERE credential_id IN ({_PLANS})"
    )
    op.execute(
        f"DELETE FROM routing_model_catalog_entries WHERE credential_id IN ({_PLANS})"
    )
    op.execute(
        "DELETE FROM organization_credentials WHERE credential_kind = 'oauth' "
        "AND oauth_provider IN ('anthropic_claude_code', 'openai_codex', "
        "'xai_grok', 'meta_muse', 'opencode_go', 'vercel_token_pass')"
    )


def downgrade() -> None:
    """Deleted plans and router rows are not restored."""
