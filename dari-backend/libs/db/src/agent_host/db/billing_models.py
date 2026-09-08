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


AUTO_RELOAD_OPERATIONAL_STATUS_VALUES = (
    "disabled",
    "pending",
    AUTO_RELOAD_OPERATIONAL_STATUS_ENABLED,
    "action_required",
    "failed",
)


ORGANIZATION_BILLING_POLICY_VERSION_VALUES = ("legacy", "savings_v1")


class OrganizationBillingState(Base):
    """Organization balance, admission facts, and customer billing intent."""

    __tablename__ = "organization_billing_state"
    __table_args__ = (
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
            "stripe_customer_id IS NOT NULL OR "
            "(last_successful_payment_at IS NULL AND "
            "auto_reload_requested = false AND "
            "auto_reload_operational_status = 'disabled')",
            name="ck_organization_billing_state_payment_stripe_id_present",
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
    stripe_customer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    billing_policy_version: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'legacy'")
    )
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # May go negative: a request is admitted on a positive balance and charged
    # at finalization, so the last request before zero can overrun by its own
    # charge. Admission denies until funding covers the overrun.
    balance_usd: Mapped[Decimal] = mapped_column(
        BILLING_MONEY, nullable=False, server_default=text("0")
    )
    next_known_expiry_at: Mapped[datetime | None] = mapped_column(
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


PROVIDER_KEY_SOURCE_VALUES = ("managed", "user", "subscription")


JSON_TYPE = JSONB().with_variant(JSON(), "sqlite")


class RoutingBillingEvent(Base):
    """One immutable canonical charge, the ledger of record for a request."""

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
            "finalized_at >= admitted_at",
            name="ck_routing_billing_events_time_ordered",
        ),
        Index("uq_routing_billing_events_request_id", "request_id", unique=True),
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
