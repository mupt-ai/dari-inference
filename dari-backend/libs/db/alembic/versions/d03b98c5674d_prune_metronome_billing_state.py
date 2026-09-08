"""prune metronome billing state"""

import sqlalchemy as sa
from alembic import op

revision = "d03b98c5674d"
down_revision = "218d81a319ba"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_table("metronome_webhook_receipts")

    op.drop_constraint(
        "ck_organization_billing_state_setup_status_valid",
        "organization_billing_state",
        type_="check",
    )
    op.drop_constraint(
        "ck_organization_billing_state_ready_ids_present",
        "organization_billing_state",
        type_="check",
    )
    op.drop_constraint(
        "ck_organization_billing_state_projected_balance_nonnegative",
        "organization_billing_state",
        type_="check",
    )
    op.drop_constraint(
        "uq_organization_billing_state_metronome_contract_id",
        "organization_billing_state",
        type_="unique",
    )
    op.drop_constraint(
        "uq_organization_billing_state_metronome_customer_id",
        "organization_billing_state",
        type_="unique",
    )
    op.drop_column("organization_billing_state", "last_repair_attempt_at")
    op.drop_column("organization_billing_state", "metronome_contract_id")
    op.drop_column("organization_billing_state", "setup_status")
    op.drop_column("organization_billing_state", "metronome_customer_id")
    op.drop_column("organization_billing_state", "last_local_increment_at")
    op.drop_column("organization_billing_state", "metronome_balance_observed_at")
    op.alter_column(
        "organization_billing_state",
        "projected_spendable_balance_usd",
        new_column_name="balance_usd",
    )

    for constraint_name in (
        "ck_routing_billing_events_delivery_status_valid",
        "ck_routing_billing_events_ingested_time_coherent",
        "ck_routing_billing_events_attempt_count_nonnegative",
        "ck_routing_billing_events_not_billable_zero_charge",
        "ck_routing_billing_events_active_delivery_charge_coherent",
        "ck_routing_billing_events_delivery_timestamp_coherent",
        "ck_routing_billing_events_task_enqueue_coherent",
        "ck_routing_billing_events_attempt_time_coherent",
    ):
        op.drop_constraint(constraint_name, "routing_billing_events", type_="check")
    op.drop_index(
        "ix_routing_billing_events_delivery_due",
        table_name="routing_billing_events",
        postgresql_where=sa.text("delivery_status = 'pending'"),
    )
    for column_name in (
        "task_enqueued_at",
        "metronome_event_timestamp",
        "delivery_status",
        "stale_alerted_at",
        "last_delivery_attempt_at",
        "last_delivery_error",
        "delivery_attempt_count",
        "delivery_task_name",
        "billed_period_shifted",
        "ingested_at",
    ):
        op.drop_column("routing_billing_events", column_name)


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "routing_billing_events",
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column(
            "billed_period_shifted",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column("delivery_task_name", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column(
            "delivery_attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column("last_delivery_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column("last_delivery_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "routing_billing_events",
        sa.Column("stale_alerted_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Every existing row is a recorded charge; restoring the outbox marks it
    # pending delivery exactly as the original schema would have.
    op.add_column(
        "routing_billing_events",
        sa.Column(
            "delivery_status",
            sa.Text(),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
    )
    op.alter_column("routing_billing_events", "delivery_status", server_default=None)
    op.add_column(
        "routing_billing_events",
        sa.Column("metronome_event_timestamp", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE routing_billing_events SET metronome_event_timestamp = finalized_at"
    )
    op.add_column(
        "routing_billing_events",
        sa.Column("task_enqueued_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_routing_billing_events_delivery_due",
        "routing_billing_events",
        ["finalized_at", "id"],
        unique=False,
        postgresql_where=sa.text("delivery_status = 'pending'"),
        sqlite_where=sa.text("delivery_status = 'pending'"),
    )
    op.create_check_constraint(
        "ck_routing_billing_events_ingested_time_coherent",
        "routing_billing_events",
        "(delivery_status = 'ingested' AND ingested_at IS NOT NULL) OR (delivery_status <> 'ingested' AND ingested_at IS NULL)",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_delivery_timestamp_coherent",
        "routing_billing_events",
        "(delivery_status = 'not_billable' AND metronome_event_timestamp IS NULL) OR (delivery_status <> 'not_billable' AND metronome_event_timestamp IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_active_delivery_charge_coherent",
        "routing_billing_events",
        "billing_policy_version <> 'savings_v1' OR (customer_charge_usd = 0 AND delivery_status = 'not_billable') OR (customer_charge_usd > 0 AND delivery_status <> 'not_billable')",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_not_billable_zero_charge",
        "routing_billing_events",
        "delivery_status <> 'not_billable' OR customer_charge_usd = 0",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_delivery_status_valid",
        "routing_billing_events",
        "delivery_status in ('pending', 'ingested', 'dead_letter', 'not_billable')",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_attempt_time_coherent",
        "routing_billing_events",
        "(delivery_attempt_count = 0 AND last_delivery_attempt_at IS NULL) OR (delivery_attempt_count > 0 AND last_delivery_attempt_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_task_enqueue_coherent",
        "routing_billing_events",
        "(delivery_task_name IS NULL AND task_enqueued_at IS NULL) OR (delivery_task_name IS NOT NULL AND task_enqueued_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_routing_billing_events_attempt_count_nonnegative",
        "routing_billing_events",
        "delivery_attempt_count >= 0",
    )

    op.alter_column(
        "organization_billing_state",
        "balance_usd",
        new_column_name="projected_spendable_balance_usd",
    )
    op.add_column(
        "organization_billing_state",
        sa.Column(
            "metronome_balance_observed_at", sa.DateTime(timezone=True), nullable=True
        ),
    )
    op.add_column(
        "organization_billing_state",
        sa.Column("last_local_increment_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "organization_billing_state",
        sa.Column("metronome_customer_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "organization_billing_state",
        sa.Column(
            "setup_status",
            sa.Text(),
            server_default=sa.text("'unprovisioned'"),
            nullable=False,
        ),
    )
    op.add_column(
        "organization_billing_state",
        sa.Column("metronome_contract_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "organization_billing_state",
        sa.Column("last_repair_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_organization_billing_state_metronome_customer_id",
        "organization_billing_state",
        ["metronome_customer_id"],
    )
    op.create_unique_constraint(
        "uq_organization_billing_state_metronome_contract_id",
        "organization_billing_state",
        ["metronome_contract_id"],
    )
    # A balance below zero has no representation in the previous schema.
    op.execute(
        "UPDATE organization_billing_state SET projected_spendable_balance_usd = 0 "
        "WHERE projected_spendable_balance_usd < 0"
    )
    op.create_check_constraint(
        "ck_organization_billing_state_projected_balance_nonnegative",
        "organization_billing_state",
        "projected_spendable_balance_usd >= 0",
    )
    op.create_check_constraint(
        "ck_organization_billing_state_ready_ids_present",
        "organization_billing_state",
        "setup_status <> 'ready' OR (metronome_customer_id IS NOT NULL AND metronome_contract_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_organization_billing_state_setup_status_valid",
        "organization_billing_state",
        "setup_status in ('unprovisioned', 'provisioning', 'ready', 'provisioning_failed')",
    )

    op.create_table(
        "metronome_webhook_receipts",
        sa.Column("notification_id", sa.Text(), nullable=False),
        sa.Column("notification_type", sa.Text(), nullable=False),
        sa.Column("metronome_customer_id", sa.Text(), nullable=True),
        sa.Column("metronome_contract_id", sa.Text(), nullable=True),
        sa.Column("organization_id", sa.Text(), nullable=True),
        sa.Column(
            "disposition",
            sa.Text(),
            server_default=sa.text("'processed'"),
            nullable=False,
        ),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "disposition in ('processed', 'invalid')",
            name="ck_metronome_webhook_receipts_disposition_valid",
        ),
        sa.CheckConstraint(
            "metronome_contract_id IS NULL OR metronome_customer_id IS NOT NULL",
            name="ck_metronome_webhook_receipts_contract_requires_customer",
        ),
        sa.CheckConstraint(
            "processed_at >= received_at",
            name="ck_metronome_webhook_receipts_time_ordered",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_metronome_webhook_receipts_org_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "notification_id", name="pk_metronome_webhook_receipts_notification_id"
        ),
    )
