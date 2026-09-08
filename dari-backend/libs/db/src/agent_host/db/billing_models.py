"""Savings billing tables: organization state, leases, funding, purchases, events."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_host.domain import (
    BILLING_MONEY_SCALE,
    AUTO_RELOAD_OPERATIONAL_STATUS_ENABLED,
    BILLING_FUNDING_KIND_VALUES,
    BILLING_POLICY_VERSION_SAVINGS_V1,
    BILLING_POLICY_VERSION_VALUES,
    ROUTING_BILLING_TERMINAL_OUTCOME_VALUES,
    SAVINGS_V1_MAXIMUM_PURCHASE_USD,
    SAVINGS_V1_MINIMUM_PURCHASE_USD,
)

from .base import Base

BILLING_MONEY = Numeric(20, BILLING_MONEY_SCALE)


def sql_values(values: tuple[str, ...]) -> str:
    """Render frozen text-state values for named SQL checks."""
    return ", ".join(f"'{value}'" for value in values)


ORGANIZATION_BILLING_SETUP_STATUS_VALUES = (
    "unprovisioned",
    "provisioning",
    "ready",
    "provisioning_failed",
)


AUTO_RELOAD_OPERATIONAL_STATUS_VALUES = (
    "disabled",
    "pending",
    AUTO_RELOAD_OPERATIONAL_STATUS_ENABLED,
    "action_required",
    "failed",
)


ORGANIZATION_BILLING_POLICY_VERSION_VALUES = ("legacy", "savings_v1")


class OrganizationBillingState(Base):
    """Local admission cache and customer-controlled billing intent."""

    __tablename__ = "organization_billing_state"
    __table_args__ = (
        CheckConstraint(
            f"setup_status in ({sql_values(ORGANIZATION_BILLING_SETUP_STATUS_VALUES)})",
            name="ck_organization_billing_state_setup_status_valid",
        ),
        CheckConstraint(
            "billing_policy_version in "
            f"({sql_values(ORGANIZATION_BILLING_POLICY_VERSION_VALUES)})",
            name="ck_org_billing_state_policy_version_valid",
        ),
        CheckConstraint(
            "auto_reload_operational_status in "
            f"({sql_values(AUTO_RELOAD_OPERATIONAL_STATUS_VALUES)})",
            name="ck_organization_billing_state_reload_status_valid",
        ),
        CheckConstraint(
            "projected_spendable_balance_usd >= 0",
            name="ck_organization_billing_state_projected_balance_nonnegative",
        ),
        CheckConstraint(
            "concurrency_limit_override IS NULL OR concurrency_limit_override > 0",
            name="ck_organization_billing_state_concurrency_override_positive",
        ),
        CheckConstraint(
            "(risk_block_reason IS NULL AND risk_blocked_at IS NULL) OR "
            "(risk_block_reason IS NOT NULL AND risk_blocked_at IS NOT NULL)",
            name="ck_organization_billing_state_risk_block_coherent",
        ),
        CheckConstraint(
            "(auto_reload_operational_status = 'action_required' AND "
            "auto_reload_action_payment_intent_id IS NOT NULL) OR "
            "(auto_reload_operational_status <> 'action_required' AND "
            "auto_reload_action_payment_intent_id IS NULL)",
            name="ck_organization_billing_state_reload_action_coherent",
        ),
        CheckConstraint(
            "setup_status <> 'ready' OR "
            "(metronome_customer_id IS NOT NULL AND "
            "metronome_contract_id IS NOT NULL)",
            name="ck_organization_billing_state_ready_ids_present",
        ),
        CheckConstraint(
            "stripe_customer_id IS NOT NULL OR "
            "(last_successful_payment_at IS NULL AND "
            "auto_reload_requested = false AND "
            "auto_reload_operational_status = 'disabled')",
            name="ck_organization_billing_state_payment_stripe_id_present",
        ),
        UniqueConstraint(
            "metronome_customer_id",
            name="uq_organization_billing_state_metronome_customer_id",
        ),
        UniqueConstraint(
            "metronome_contract_id",
            name="uq_organization_billing_state_metronome_contract_id",
        ),
        UniqueConstraint(
            "stripe_customer_id",
            name="uq_organization_billing_state_stripe_customer_id",
        ),
    )

    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_billing_state_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    metronome_customer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metronome_contract_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    setup_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'unprovisioned'")
    )
    billing_policy_version: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'legacy'")
    )
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    projected_spendable_balance_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False, server_default=text("0")
    )
    metronome_balance_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_local_increment_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_known_expiry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_repair_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    auto_reload_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    auto_reload_operational_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'disabled'")
    )
    auto_reload_attention_reason: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    auto_reload_action_payment_intent_id: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    last_successful_payment_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    concurrency_limit_override: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    risk_block_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_blocked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    payment_method_desired_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_method_confirmed_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_method_setup_session_id: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RoutingRequestLease(Base):
    """One cross-instance organization-concurrency lease per request."""

    __tablename__ = "routing_request_leases"
    __table_args__ = (
        Index(
            "ix_routing_request_leases_counting_organization_expires_at",
            "organization_id",
            "expires_at",
            postgresql_where=text("counts_toward_concurrency = true"),
            sqlite_where=text("counts_toward_concurrency = 1"),
        ),
        Index("ix_routing_request_leases_expires_at", "expires_at"),
    )

    request_id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_request_leases_organization_id_organizations",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    counts_toward_concurrency: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )


BILLING_PURCHASE_STATUS_VALUES = (
    "pending",
    "action_required",
    "succeeded",
    "failed",
)


METRONOME_WEBHOOK_DISPOSITION_VALUES = (
    "processed",
    "invalid",
)


class BillingPurchaseOperation(Base):
    """Durable state for one customer-initiated payment-gated purchase."""

    __tablename__ = "billing_purchase_operations"
    __table_args__ = (
        CheckConstraint(
            f"amount_usd >= {SAVINGS_V1_MINIMUM_PURCHASE_USD} AND "
            f"amount_usd <= {SAVINGS_V1_MAXIMUM_PURCHASE_USD}",
            name="ck_billing_purchase_operations_amount_in_range",
        ),
        CheckConstraint(
            f"status in ({sql_values(BILLING_PURCHASE_STATUS_VALUES)})",
            name="ck_billing_purchase_operations_status_valid",
        ),
        CheckConstraint(
            "status <> 'action_required' OR (metronome_commit_id IS NOT NULL AND "
            "metronome_invoice_id IS NOT NULL AND "
            "stripe_payment_intent_id IS NOT NULL)",
            name="ck_billing_purchase_operations_action_reference_present",
        ),
        CheckConstraint(
            "status <> 'succeeded' OR (metronome_commit_id IS NOT NULL AND "
            "metronome_invoice_id IS NOT NULL AND "
            "stripe_payment_intent_id IS NOT NULL)",
            name="ck_billing_purchase_operations_success_evidence_present",
        ),
        CheckConstraint(
            "(status IN ('succeeded', 'failed') AND completed_at IS NOT NULL) OR "
            "(status IN ('pending', 'action_required') AND completed_at IS NULL)",
            name="ck_billing_purchase_operations_completion_time_coherent",
        ),
        UniqueConstraint(
            "metronome_idempotency_key",
            name="uq_billing_purchase_operations_metronome_idempotency_key",
        ),
        UniqueConstraint(
            "metronome_commit_id",
            name="uq_billing_purchase_operations_metronome_commit_id",
        ),
        UniqueConstraint(
            "metronome_invoice_id",
            name="uq_billing_purchase_operations_metronome_invoice_id",
        ),
        UniqueConstraint(
            "stripe_payment_intent_id",
            name="uq_billing_purchase_operations_stripe_payment_intent_id",
        ),
        Index(
            "uq_billing_purchase_operations_org_purchase_id",
            "organization_id",
            "purchase_id",
            unique=True,
        ),
        Index(
            "uq_billing_purchase_operations_active_org",
            "organization_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'action_required')"),
            sqlite_where=text("status IN ('pending', 'action_required')"),
        ),
        Index(
            "ix_billing_purchase_operations_organization_created_at",
            "organization_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    purchase_id: Mapped[str] = mapped_column(Text, nullable=False)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_billing_purchase_operations_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    amount_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    requested_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    metronome_idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    metronome_commit_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metronome_invoice_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MetronomeWebhookReceipt(Base):
    """Processed Metronome notification ID for durable duplicate suppression."""

    __tablename__ = "metronome_webhook_receipts"
    __table_args__ = (
        CheckConstraint(
            "processed_at >= received_at",
            name="ck_metronome_webhook_receipts_time_ordered",
        ),
        CheckConstraint(
            f"disposition in ({sql_values(METRONOME_WEBHOOK_DISPOSITION_VALUES)})",
            name="ck_metronome_webhook_receipts_disposition_valid",
        ),
        CheckConstraint(
            "metronome_contract_id IS NULL OR metronome_customer_id IS NOT NULL",
            name="ck_metronome_webhook_receipts_contract_requires_customer",
        ),
        PrimaryKeyConstraint(
            "notification_id",
            name="pk_metronome_webhook_receipts_notification_id",
        ),
    )

    notification_id: Mapped[str] = mapped_column(Text, nullable=False)
    notification_type: Mapped[str] = mapped_column(Text, nullable=False)
    metronome_customer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metronome_contract_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_metronome_webhook_receipts_org_organizations",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    disposition: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="processed",
        server_default=text("'processed'"),
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


BILLING_FUNDING_STATUS_VALUES = ("pending", "released", "failed")


class BillingFundingReceipt(Base):
    """One local idempotency claim for one Metronome funding instrument."""

    __tablename__ = "billing_funding_receipts"
    __table_args__ = (
        CheckConstraint(
            f"funding_kind in ({sql_values(BILLING_FUNDING_KIND_VALUES)})",
            name="ck_billing_funding_receipts_kind_valid",
        ),
        CheckConstraint(
            "source_id <> ''",
            name="ck_billing_funding_receipts_source_id_non_empty",
        ),
        CheckConstraint(
            "requested_amount_usd > 0",
            name="ck_billing_funding_receipts_amount_positive",
        ),
        CheckConstraint(
            "requested_expires_at IS NOT NULL",
            name="ck_billing_funding_receipts_requested_expiry_present",
        ),
        CheckConstraint(
            f"status in ({sql_values(BILLING_FUNDING_STATUS_VALUES)})",
            name="ck_billing_funding_receipts_status_valid",
        ),
        CheckConstraint(
            "status <> 'released' OR metronome_instrument_id IS NOT NULL",
            name="ck_billing_funding_receipts_release_instrument_present",
        ),
        UniqueConstraint(
            "organization_id",
            "funding_kind",
            "source_id",
            name="uq_billing_funding_receipts_source",
        ),
        Index(
            "uq_billing_funding_receipts_trial_claim_key",
            "trial_claim_key",
            unique=True,
            postgresql_where=text("trial_claim_key IS NOT NULL"),
            sqlite_where=text("trial_claim_key IS NOT NULL"),
        ),
        Index(
            "uq_billing_funding_receipts_metronome_instrument_id",
            "metronome_instrument_id",
            unique=True,
            postgresql_where=text("metronome_instrument_id IS NOT NULL"),
            sqlite_where=text("metronome_instrument_id IS NOT NULL"),
        ),
        Index(
            "ix_billing_funding_receipts_organization_created_at",
            "organization_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_billing_funding_receipts_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    funding_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    trial_claim_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_amount_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    requested_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    metronome_instrument_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_billing_funding_receipts_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


ROUTING_BILLING_DELIVERY_STATUS_VALUES = (
    "pending",
    "ingested",
    "dead_letter",
    "not_billable",
)


PROVIDER_KEY_SOURCE_VALUES = ("managed", "user", "subscription")


JSON_TYPE = JSONB().with_variant(JSON(), "sqlite")


class RoutingBillingEvent(Base):
    """One immutable canonical charge plus its Metronome delivery state."""

    __tablename__ = "routing_billing_events"
    __table_args__ = (
        CheckConstraint(
            "id <> '' AND length(id) <= 128",
            name="ck_routing_billing_events_id_valid",
        ),
        CheckConstraint(
            "request_id <> ''",
            name="ck_routing_billing_events_request_id_non_empty",
        ),
        CheckConstraint(
            f"billing_policy_version in ({sql_values(BILLING_POLICY_VERSION_VALUES)})",
            name="ck_routing_billing_events_policy_version_valid",
        ),
        CheckConstraint(
            "event_schema_version > 0",
            name="ck_routing_billing_events_schema_version_positive",
        ),
        CheckConstraint(
            f"terminal_outcome in "
            f"({sql_values(ROUTING_BILLING_TERMINAL_OUTCOME_VALUES)})",
            name="ck_routing_billing_events_terminal_outcome_valid",
        ),
        CheckConstraint(
            f"delivery_status in "
            f"({sql_values(ROUTING_BILLING_DELIVERY_STATUS_VALUES)})",
            name="ck_routing_billing_events_delivery_status_valid",
        ),
        CheckConstraint(
            "provider_key_source IS NULL OR provider_key_source in "
            f"({sql_values(PROVIDER_KEY_SOURCE_VALUES)})",
            name="ck_routing_billing_events_key_source_valid",
        ),
        CheckConstraint(
            "provider_input_cost_usd >= 0 "
            "AND provider_cache_read_cost_usd >= 0 "
            "AND provider_cache_write_cost_usd >= 0 "
            "AND provider_output_cost_usd >= 0 "
            "AND provider_cost_usd >= 0 "
            "AND billable_provider_cost_usd >= 0 "
            "AND benchmark_replay_cost_usd >= 0 "
            "AND positive_savings_usd >= 0 "
            "AND router_fee_usd >= 0 "
            "AND customer_charge_usd >= 0",
            name="ck_routing_billing_events_money_nonnegative",
        ),
        CheckConstraint(
            "(provider_input_tokens IS NULL OR provider_input_tokens >= 0) "
            "AND (provider_cache_read_tokens IS NULL OR "
            "provider_cache_read_tokens >= 0) "
            "AND (provider_cache_write_tokens IS NULL OR "
            "provider_cache_write_tokens >= 0) "
            "AND (provider_output_tokens IS NULL OR provider_output_tokens >= 0)",
            name="ck_routing_billing_events_tokens_nonnegative",
        ),
        CheckConstraint(
            "provider_cost_usd = provider_input_cost_usd + "
            "provider_cache_read_cost_usd + provider_cache_write_cost_usd + "
            "provider_output_cost_usd",
            name="ck_routing_billing_events_provider_cost_components",
        ),
        CheckConstraint(
            "positive_savings_usd = CASE WHEN raw_savings_usd > 0 "
            "THEN raw_savings_usd ELSE 0 END",
            name="ck_routing_billing_events_positive_savings_clamped",
        ),
        CheckConstraint(
            "billable_provider_cost_usd <= provider_cost_usd",
            name="ck_routing_billing_events_billable_provider_cost_bounded",
        ),
        CheckConstraint(
            "customer_charge_usd = billable_provider_cost_usd + router_fee_usd",
            name="ck_routing_billing_events_customer_charge_components",
        ),
        CheckConstraint(
            "(delivery_status = 'ingested' AND ingested_at IS NOT NULL) "
            "OR (delivery_status <> 'ingested' AND ingested_at IS NULL)",
            name="ck_routing_billing_events_ingested_time_coherent",
        ),
        CheckConstraint(
            "delivery_attempt_count >= 0",
            name="ck_routing_billing_events_attempt_count_nonnegative",
        ),
        CheckConstraint(
            "delivery_status <> 'not_billable' OR customer_charge_usd = 0",
            name="ck_routing_billing_events_not_billable_zero_charge",
        ),
        CheckConstraint(
            f"billing_policy_version <> '{BILLING_POLICY_VERSION_SAVINGS_V1}' OR "
            "(customer_charge_usd = 0 AND delivery_status = 'not_billable') OR "
            "(customer_charge_usd > 0 AND delivery_status <> 'not_billable')",
            name="ck_routing_billing_events_active_delivery_charge_coherent",
        ),
        CheckConstraint(
            "finalized_at >= admitted_at",
            name="ck_routing_billing_events_time_ordered",
        ),
        CheckConstraint(
            "(delivery_status = 'not_billable' AND "
            "metronome_event_timestamp IS NULL) OR "
            "(delivery_status <> 'not_billable' AND "
            "metronome_event_timestamp IS NOT NULL)",
            name="ck_routing_billing_events_delivery_timestamp_coherent",
        ),
        CheckConstraint(
            "(delivery_task_name IS NULL AND task_enqueued_at IS NULL) OR "
            "(delivery_task_name IS NOT NULL AND task_enqueued_at IS NOT NULL)",
            name="ck_routing_billing_events_task_enqueue_coherent",
        ),
        CheckConstraint(
            "(delivery_attempt_count = 0 AND last_delivery_attempt_at IS NULL) OR "
            "(delivery_attempt_count > 0 AND last_delivery_attempt_at IS NOT NULL)",
            name="ck_routing_billing_events_attempt_time_coherent",
        ),
        Index("uq_routing_billing_events_request_id", "request_id", unique=True),
        Index(
            "ix_routing_billing_events_delivery_due",
            "finalized_at",
            "id",
            postgresql_where=text("delivery_status = 'pending'"),
            sqlite_where=text("delivery_status = 'pending'"),
        ),
        Index(
            "ix_routing_billing_events_organization_finalized_at",
            "organization_id",
            "finalized_at",
        ),
        Index(
            "ix_routing_billing_events_routing_request_id",
            "routing_request_id",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_billing_events_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    routing_request_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name="fk_routing_billing_events_routing_request_id_routing_requests",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    request_id: Mapped[str] = mapped_column(Text, nullable=False)
    billing_policy_version: Mapped[str] = mapped_column(Text, nullable=False)
    event_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_attempts: Mapped[list[dict[str, object]]] = mapped_column(
        JSON_TYPE,
        nullable=False,
    )
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_key_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    provider_cache_read_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    provider_cache_write_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    provider_output_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    provider_input_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    provider_cache_read_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    provider_cache_write_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    provider_output_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    provider_cost_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    provider_pricing_known: Mapped[bool] = mapped_column(Boolean, nullable=False)
    billable_provider_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    benchmark_replay_cost_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False
    )
    benchmark_pricing_known: Mapped[bool] = mapped_column(Boolean, nullable=False)
    raw_savings_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    positive_savings_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    router_fee_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    customer_charge_usd: Mapped[Decimal] = mapped_column(BILLING_MONEY, nullable=False)
    terminal_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    admitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finalized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    delivery_status: Mapped[str] = mapped_column(Text, nullable=False)
    metronome_event_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivery_task_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_enqueued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_delivery_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivery_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    ingested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_delivery_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    stale_alerted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    billed_period_shifted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
