"""drop admission stamp constraints

Revision ID: 1420307513c3
Revises: 5c93bad504ac
Create Date: 2026-09-14 23:30:00.000000
"""

from alembic import op

revision = "1420307513c3"
down_revision = "5c93bad504ac"
branch_labels = None
depends_on = None

# Routing no longer asks the control plane for a billing admission, so a
# request's billing facts arrive without a policy version or admission time.
# These check constraints were the only schema tying the two pairs together;
# the stamp columns themselves go with the admission code path.
FACTS_COHERENT = (
    "(billing_terminal_outcome IS NULL AND billing_provider_attempts IS NULL) OR "
    "(billing_terminal_outcome IS NOT NULL AND billing_provider_attempts IS NOT NULL)"
)
STAMP_COHERENT = (
    "(billing_policy_version IS NULL AND admitted_at IS NULL AND "
    "billing_terminal_outcome IS NULL AND billing_provider_attempts IS NULL) OR "
    "(billing_policy_version IS NOT NULL AND admitted_at IS NOT NULL AND "
    "billing_terminal_outcome IS NOT NULL AND billing_provider_attempts IS NOT NULL)"
)
POLICY_VALID = (
    "billing_policy_version IS NULL OR billing_policy_version in "
    "('legacy', 'savings_v1')"
)


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint(
        "ck_routing_requests_billing_admission_stamp_coherent",
        "routing_requests",
        type_="check",
    )
    op.drop_constraint(
        "ck_routing_requests_billing_policy_version_valid",
        "routing_requests",
        type_="check",
    )
    op.create_check_constraint(
        "ck_routing_requests_billing_facts_coherent",
        "routing_requests",
        FACTS_COHERENT,
    )


def downgrade() -> None:
    """Revert the migration.

    Rows ingested after the upgrade carry billing facts without a stamp, a
    shape the restored constraints reject, so their facts are cleared first.
    """
    op.drop_constraint(
        "ck_routing_requests_billing_facts_coherent",
        "routing_requests",
        type_="check",
    )
    op.execute(
        "UPDATE routing_requests "
        "SET billing_terminal_outcome = NULL, billing_provider_attempts = NULL "
        "WHERE billing_policy_version IS NULL AND billing_terminal_outcome IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_routing_requests_billing_policy_version_valid",
        "routing_requests",
        POLICY_VALID,
    )
    op.create_check_constraint(
        "ck_routing_requests_billing_admission_stamp_coherent",
        "routing_requests",
        STAMP_COHERENT,
    )
