"""remove github copilot subscriptions

Dari no longer serves GitHub Copilot plans. Remove the connected plans, which
the API can no longer parse, and the router rows that chose Copilot.
"""

from alembic import op

revision = "abed511d8481"
down_revision = "fabd39d6669c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        "DELETE FROM model_router_enabled_models WHERE provider = 'github-copilot'"
    )
    op.execute(
        "DELETE FROM model_router_provider_credential_bindings "
        "WHERE provider = 'github-copilot'"
    )
    op.execute(
        "DELETE FROM organization_credentials WHERE oauth_provider = 'github_copilot'"
    )
    op.execute("DELETE FROM local_subscriptions WHERE provider = 'github_copilot'")


def downgrade() -> None:
    """Deleted plans and router rows are not restored."""
