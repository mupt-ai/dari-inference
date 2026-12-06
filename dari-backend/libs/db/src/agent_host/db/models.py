"""ORM models for durable Dari backend resources."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_host.domain import (
    ROUTING_BILLING_TERMINAL_OUTCOME_VALUES,
    OrganizationApiKeyKind,
    OrganizationRole,
)

from .base import Base

JSON_TYPE = JSONB().with_variant(JSON(), "sqlite")


class User(Base):
    """One Dari user mirrored from Supabase Auth."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    supabase_user_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    email: Mapped[str | None] = mapped_column(
        Text, nullable=True, unique=True, index=True
    )
    phone: Mapped[str | None] = mapped_column(
        Text, nullable=True, unique=True, index=True
    )
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    created_organizations: Mapped[list["Organization"]] = relationship(
        back_populates="created_by_user",
        foreign_keys="Organization.created_by_user_id",
    )
    personal_organization: Mapped["Organization | None"] = relationship(
        back_populates="personal_owner_user",
        foreign_keys="Organization.personal_owner_user_id",
        uselist=False,
    )
    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="user",
        foreign_keys="OrganizationMembership.user_id",
    )
    created_api_keys: Mapped[list["OrganizationApiKey"]] = relationship(
        back_populates="created_by_user",
        foreign_keys="OrganizationApiKey.created_by_user_id",
    )


class Organization(Base):
    """Tenant boundary for all org-owned platform resources."""

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True, index=True)
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organizations_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    personal_owner_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organizations_personal_owner_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
        unique=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_by_user: Mapped[User] = relationship(
        back_populates="created_organizations",
        foreign_keys=[created_by_user_id],
    )
    personal_owner_user: Mapped["User | None"] = relationship(
        back_populates="personal_organization",
        foreign_keys=[personal_owner_user_id],
    )
    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="organization",
        foreign_keys="OrganizationMembership.organization_id",
    )
    invitations: Mapped[list["OrganizationInvitation"]] = relationship(
        back_populates="organization",
        foreign_keys="OrganizationInvitation.organization_id",
    )
    api_keys: Mapped[list["OrganizationApiKey"]] = relationship(
        back_populates="organization",
        foreign_keys="OrganizationApiKey.organization_id",
    )
    model_routers: Mapped[list["ModelRouter"]] = relationship(
        back_populates="organization",
        foreign_keys="ModelRouter.organization_id",
    )
    evals: Mapped[list["Eval"]] = relationship(
        back_populates="organization",
        foreign_keys="Eval.organization_id",
    )
    credit_grants: Mapped[list["OrganizationCreditGrant"]] = relationship(
        back_populates="organization",
        foreign_keys="OrganizationCreditGrant.organization_id",
    )


class OrganizationMembership(Base):
    """One user's active membership in one organization."""

    __tablename__ = "organization_memberships"

    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_memberships_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_memberships_user_id_users",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    role: Mapped[OrganizationRole] = mapped_column(
        SQLEnum(
            OrganizationRole,
            name="organization_role",
            native_enum=False,
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent_preferences: Mapped[dict[str, bool] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )

    organization: Mapped[Organization] = relationship(
        back_populates="memberships",
        foreign_keys=[organization_id],
    )
    user: Mapped[User] = relationship(
        back_populates="memberships",
        foreign_keys=[user_id],
    )


class OrganizationInvitation(Base):
    """Pending invitation to join an organization."""

    __tablename__ = "organization_invitations"
    __table_args__ = (
        Index(
            "ix_organization_invitations_organization_id_email",
            "organization_id",
            "email",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_invitations_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[OrganizationRole] = mapped_column(
        SQLEnum(
            OrganizationRole,
            name="organization_role",
            native_enum=False,
        ),
        nullable=False,
    )
    invited_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_invitations_invited_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship(
        back_populates="invitations",
        foreign_keys=[organization_id],
    )


class OrganizationApiKey(Base):
    """One org-scoped API credential."""

    __tablename__ = "organization_api_keys"
    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_organization_api_keys_key_hash"),
        UniqueConstraint("key_prefix", name="uq_organization_api_keys_key_prefix"),
        CheckConstraint(
            "key_type in ('management', 'routing')",
            name="ck_organization_api_keys_key_type_valid",
        ),
        CheckConstraint(
            "created_for_user_id IS NULL OR attributed_to_user_id IS NULL",
            name="ck_organization_api_keys_user_identity_exclusive",
        ),
        ForeignKeyConstraint(
            ["organization_id", "attributed_to_user_id"],
            [
                "organization_memberships.organization_id",
                "organization_memberships.user_id",
            ],
            name="fk_organization_api_keys_attribution_membership",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_organization_api_keys_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_api_keys_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    key_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    key_hash: Mapped[str] = mapped_column(Text, nullable=False)
    key_kind: Mapped[OrganizationApiKeyKind] = mapped_column(
        SQLEnum(
            OrganizationApiKeyKind,
            name="organization_api_key_kind",
            native_enum=False,
        ),
        nullable=False,
    )
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_api_keys_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    created_for_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_api_keys_created_for_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    attributed_to_user_id: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        index=True,
    )
    device_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    key_type: Mapped[str] = mapped_column(Text, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    organization: Mapped[Organization] = relationship(
        back_populates="api_keys",
        foreign_keys=[organization_id],
    )
    created_by_user: Mapped[User] = relationship(
        back_populates="created_api_keys",
        foreign_keys=[created_by_user_id],
    )


def _routing_model_catalog_entry_id_default(context: Any) -> str:
    params = context.get_current_parameters()
    model_id = str(params["id"])
    organization_id = params.get("organization_id")
    return model_id if organization_id is None else f"{organization_id}:{model_id}"


class RoutingModelCatalogEntry(Base):
    """One platform or org-configured model available to routers."""

    __tablename__ = "routing_model_catalog_entries"
    __table_args__ = (
        CheckConstraint(
            "input_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_input_cost_nonnegative",
        ),
        CheckConstraint(
            "output_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_output_cost_nonnegative",
        ),
        CheckConstraint(
            "cached_input_cost_per_mtok IS NULL OR cached_input_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_cached_input_cost_nonnegative",
        ),
        CheckConstraint(
            "cache_write_cost_per_mtok IS NULL OR cache_write_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_cache_write_cost_nonnegative",
        ),
        Index(
            "uq_routing_model_catalog_entries_global_id",
            "id",
            unique=True,
            postgresql_where=text("organization_id IS NULL"),
            sqlite_where=text("organization_id IS NULL"),
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_routing_model_catalog_entries_organization_id_id",
        ),
    )

    catalog_entry_id: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
        default=_routing_model_catalog_entry_id_default,
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_model_catalog_entries_organization_id_organizations",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    native_model_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organization_credentials.id",
            name="fk_routing_model_catalog_entries_credential_id_org_credentials",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    api: Mapped[str | None] = mapped_column(Text, nullable=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supported_thinking_levels: Mapped[list[str] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    supports_managed_key: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    input_cost_per_mtok: Mapped[float] = mapped_column(Float, nullable=False)
    output_cost_per_mtok: Mapped[float] = mapped_column(Float, nullable=False)
    # NULL means the provider publishes no cached prompt rate for this model:
    # cached tokens bill at the input rate.
    cached_input_cost_per_mtok: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    cache_write_cost_per_mtok: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ModelRouter(Base):
    """One org-scoped model router configuration."""

    __tablename__ = "model_routers"
    __table_args__ = (
        CheckConstraint(
            "routing_strategy in ('dari', 'custom')",
            name="ck_model_routers_routing_strategy_values",
        ),
        CheckConstraint(
            "primary_retries between 0 and 5",
            name="ck_model_routers_primary_retries_range",
        ),
        Index(
            "ix_model_routers_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
        Index(
            "uq_model_routers_active_default_per_organization",
            "organization_id",
            unique=True,
            postgresql_where=text("is_default AND deleted_at IS NULL"),
            sqlite_where=text("is_default = 1 AND deleted_at IS NULL"),
        ),
        Index(
            "uq_model_routers_active_client_key_per_organization",
            "organization_id",
            "client_key",
            unique=True,
            postgresql_where=text("client_key IS NOT NULL AND deleted_at IS NULL"),
            sqlite_where=text("client_key IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_model_routers_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    client_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    provider_names: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False)
    routing_strategy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="dari"
    )
    custom_config_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    # {"main": model | null, "subagent": model | null}; null routes every role.
    role_models: Mapped[dict[str, str | None] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    # {"main": text | null, "subagent": text | null}, appended to each role's
    # system prompt.
    role_prompts: Mapped[dict[str, str | None] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    model_thinking_levels: Mapped[dict[str, list[str]] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    model_output_token_overrides: Mapped[dict[str, dict[str, int]] | None] = (
        mapped_column(
            JSON_TYPE,
            nullable=True,
        )
    )
    # A banked reset is spent on a plan only when it would otherwise stay out
    # at least this long (or the reset would expire first).
    reset_min_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("24")
    )
    speculative_routing: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    session_pinning: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    native_compaction: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    primary_retries: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    eval_score_imputation: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    image_capability_filtering: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    allow_long_context: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    lease_context_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    selector_image_input_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    zdr: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
    )
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_model_routers_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship(
        back_populates="model_routers",
        foreign_keys=[organization_id],
    )
    created_by_user: Mapped[User] = relationship(foreign_keys=[created_by_user_id])
    enabled_model_links: Mapped[list["ModelRouterEnabledModel"]] = relationship(
        back_populates="router",
        cascade="all, delete-orphan",
        foreign_keys="ModelRouterEnabledModel.router_id",
        order_by="ModelRouterEnabledModel.row_index",
        passive_deletes=True,
    )
    provider_credential_bindings: Mapped[
        list["ModelRouterProviderCredentialBinding"]
    ] = relationship(
        back_populates="router",
        cascade="all, delete-orphan",
        foreign_keys="ModelRouterProviderCredentialBinding.router_id",
        order_by="ModelRouterProviderCredentialBinding.provider",
        passive_deletes=True,
    )


class ModelRouterProviderCredentialBinding(Base):
    """One managed or organization-credential binding for a router provider."""

    __tablename__ = "model_router_provider_credential_bindings"
    __table_args__ = (
        CheckConstraint(
            "(source IN ('managed', 'subscription') AND credential_id IS NULL) OR "
            "(source = 'credential' AND credential_id IS NOT NULL)",
            name="ck_model_router_provider_credentials_source_reference",
        ),
        CheckConstraint(
            "source in ('managed', 'credential', 'subscription')",
            name="ck_model_router_provider_credentials_source_values",
        ),
        Index(
            "ix_model_router_provider_credentials_credential_id",
            "credential_id",
        ),
    )

    router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_model_router_provider_credentials_router_id_model_routers",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    credential_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organization_credentials.id",
            name="fk_router_provider_credentials_credential_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    router: Mapped[ModelRouter] = relationship(
        back_populates="provider_credential_bindings",
        foreign_keys=[router_id],
    )


class ModelRouterEnabledModel(Base):
    """One enabled catalog model for one model router."""

    __tablename__ = "model_router_enabled_models"
    __table_args__ = (
        UniqueConstraint(
            "router_id",
            "row_index",
            name="uq_model_router_enabled_models_router_id_row_index",
        ),
        Index("ix_model_router_enabled_models_model_id", "model_id"),
    )

    router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_model_router_enabled_models_router_id_model_routers",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    fast_mode: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    # Where this model is served from, tried in order: "plan", "reset",
    # "api" (gateway models/sources.ts says what each means). Never null: the
    # migration filled every row and the default fills new ones; the NOT NULL
    # constraint follows in a later release.
    sources: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=True, server_default=text("'[\"plan\"]'")
    )

    router: Mapped[ModelRouter] = relationship(
        back_populates="enabled_model_links",
        foreign_keys=[router_id],
    )


class Eval(Base):
    """One model-evaluation scorecard."""

    __tablename__ = "evals"
    __table_args__ = (
        CheckConstraint("min_score < max_score", name="ck_evals_score_range_valid"),
        Index("ix_evals_organization_id_created_at", "organization_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_evals_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_score: Mapped[float] = mapped_column(Float, nullable=False)
    max_score: Mapped[float] = mapped_column(Float, nullable=False)
    created_by_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_evals_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    organization: Mapped[Organization | None] = relationship(
        back_populates="evals",
        foreign_keys=[organization_id],
    )
    created_by_user: Mapped[User | None] = relationship(
        foreign_keys=[created_by_user_id]
    )
    scores: Mapped[list["EvalScore"]] = relationship(
        back_populates="eval",
        foreign_keys="EvalScore.eval_id",
        order_by="EvalScore.row_index",
    )


class EvalScore(Base):
    """One model score within an eval scorecard."""

    __tablename__ = "eval_scores"
    __table_args__ = (
        CheckConstraint("row_index >= 0", name="ck_eval_scores_row_index_nonnegative"),
        Index("ix_eval_scores_eval_id_row_index", "eval_id", "row_index"),
        Index("ix_eval_scores_model_id", "model_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    eval_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("evals.id", name="fk_eval_scores_eval_id_evals", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    eval: Mapped[Eval] = relationship(
        back_populates="scores",
        foreign_keys=[eval_id],
    )


class OrganizationCreditGrant(Base):
    """One org-scoped credit grant for managed runtime usage."""

    __tablename__ = "organization_credit_grants"
    __table_args__ = (
        CheckConstraint(
            "amount_usd > 0",
            name="ck_organization_credit_grants_amount_positive",
        ),
        CheckConstraint(
            "grant_kind <> ''",
            name="ck_organization_credit_grants_grant_kind_non_empty",
        ),
        Index(
            "uq_organization_credit_grants_stripe_checkout_session",
            "source_type",
            "source_id",
            unique=True,
            postgresql_where=text("source_type = 'stripe_checkout_session'"),
            sqlite_where=text("source_type = 'stripe_checkout_session'"),
        ),
        Index(
            "uq_organization_credit_grants_stripe_invoice",
            "source_type",
            "source_id",
            unique=True,
            postgresql_where=text("source_type = 'stripe_invoice'"),
            sqlite_where=text("source_type = 'stripe_invoice'"),
        ),
        Index(
            "ix_organization_credit_grants_organization_id_expires_at",
            "organization_id",
            "expires_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_credit_grants_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    amount_usd: Mapped[Any] = mapped_column(Numeric(20, 10), nullable=False)
    grant_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_credit_grants_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship(
        back_populates="credit_grants",
        foreign_keys=[organization_id],
    )


class OrganizationBillingSubscription(Base):
    """One provider subscription attached to an organization billing plan."""

    __tablename__ = "organization_billing_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "provider <> ''",
            name="ck_organization_billing_subscriptions_provider_non_empty",
        ),
        CheckConstraint(
            "provider_subscription_id <> ''",
            name="ck_org_billing_subs_provider_sub_id_non_empty",
        ),
        CheckConstraint(
            "status <> ''",
            name="ck_organization_billing_subscriptions_status_non_empty",
        ),
        UniqueConstraint(
            "provider",
            "provider_subscription_id",
            name="uq_organization_billing_subscriptions_provider_subscription_id",
        ),
        Index(
            "ix_organization_billing_subscriptions_organization_id_status",
            "organization_id",
            "status",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_org_billing_subs_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_subscription_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
    )
    # Granted by a platform admin rather than paid for.
    complimentary: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class OrganizationCredential(Base):
    """One org-scoped encrypted runtime credential."""

    __tablename__ = "organization_credentials"
    __table_args__ = (
        CheckConstraint(
            "(scope = 'organization' AND organization_id IS NOT NULL AND owner_user_id IS NULL) OR "
            "(scope = 'user' AND organization_id IS NULL AND owner_user_id IS NOT NULL)",
            name="ck_organization_credentials_scope_owner",
        ),
        Index(
            "uq_organization_credentials_organization_name",
            "organization_id",
            "name",
            unique=True,
            postgresql_where=text("scope = 'organization'"),
            sqlite_where=text("scope = 'organization'"),
        ),
        Index(
            "uq_organization_credentials_user_name",
            "owner_user_id",
            "name",
            unique=True,
            postgresql_where=text("scope = 'user'"),
            sqlite_where=text("scope = 'user'"),
        ),
        Index(
            "ix_organization_credentials_organization_id_updated_at",
            "organization_id",
            "updated_at",
        ),
        Index(
            "ix_organization_credentials_owner_user_id_updated_at",
            "owner_user_id",
            "updated_at",
        ),
        Index(
            "ix_organization_credentials_organization_provider",
            "organization_id",
            "provider",
        ),
        UniqueConstraint(
            "migration_key",
            name="uq_organization_credentials_migration_key",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_organization_credentials_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    owner_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_credentials_owner_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    )
    scope: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default="organization",
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_scheme: Mapped[str | None] = mapped_column(Text, nullable=True)
    safe_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    payload_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    migration_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default="secret",
    )
    oauth_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    kms_key_name: Mapped[str] = mapped_column(Text, nullable=False)
    value_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_credentials_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    updated_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_organization_credentials_updated_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # A subscription credential's provider refused it (usage limit) until this
    # time; routers skip it and serve their fallback meanwhile.
    unavailable_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    unavailable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Models this subscription refused (a per-model usage limit) while the plan
    # still serves its others: {model: {"until": iso, "reason": text}}.
    model_holds: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    # Among one user's subscriptions for a provider, the most recently
    # activated one serves routing until it is exhausted.
    subscription_activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


COST_EVENT_KIND_LLM_CALL = "llm_call"
# Legacy hosted-agent sandbox kinds retained for historical cost_events rows.
COST_EVENT_KIND_E2B_SANDBOX_RUNTIME = "e2b_sandbox_runtime"
COST_EVENT_KIND_MODAL_SANDBOX_RUNTIME = "modal_sandbox_runtime"
# Dari's flat fee for one routing decision; charged to credits alongside
# managed provider spend.
COST_EVENT_KIND_ROUTER_FEE = "router_fee"
COST_EVENT_KIND_VALUES = (
    COST_EVENT_KIND_LLM_CALL,
    COST_EVENT_KIND_ROUTER_FEE,
    COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
    COST_EVENT_KIND_MODAL_SANDBOX_RUNTIME,
)
COST_DECIMAL = Numeric(20, 10)


class CostEvent(Base):
    """Granular, append-only cost row for one managed or user-billed unit."""

    __tablename__ = "cost_events"
    __table_args__ = (
        Index(
            "ix_cost_events_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
        Index("ix_cost_events_event_kind", "event_kind"),
        # Covers the per-request credit gate's managed-spend sum as an
        # index-only scan.
        Index(
            "ix_cost_events_organization_id_managed_cost",
            "organization_id",
            postgresql_include=["total_cost_usd"],
            postgresql_where=text("managed"),
        ),
        # Backs the write-path idempotency lookup. Deliberately not unique:
        # sandbox-runtime events reuse one provider_request_id (the sandbox
        # id) across suspend/resume billing intervals, so the key repeats
        # legitimately. Partial because request-id-less rows are never
        # looked up by this key.
        Index(
            "ix_cost_events_org_kind_provider_request_id",
            "organization_id",
            "event_kind",
            "provider_request_id",
            postgresql_where=text("provider_request_id IS NOT NULL"),
            sqlite_where=text("provider_request_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # ON DELETE SET NULL so deleting an org preserves the billing row for
    # retrospective accounting.
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_cost_events_organization_id_organizations",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    event_kind: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    managed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    provider_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    input_cost_usd: Mapped[Any | None] = mapped_column(COST_DECIMAL, nullable=True)
    cached_input_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL,
        nullable=True,
    )
    reasoning_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL,
        nullable=True,
    )
    output_cost_usd: Mapped[Any | None] = mapped_column(COST_DECIMAL, nullable=True)
    total_cost_usd: Mapped[Any] = mapped_column(COST_DECIMAL, nullable=False)
    cpu_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    vcpu_cost_usd: Mapped[Any | None] = mapped_column(COST_DECIMAL, nullable=True)
    memory_cost_usd: Mapped[Any | None] = mapped_column(COST_DECIMAL, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )


ROUTING_REQUEST_STATUS_VALUES = (
    "completed",
    "provider_error",
    "selector_error",
    "aborted",
)
ROUTING_REQUEST_STATUS_SQL = ", ".join(
    f"'{status}'" for status in ROUTING_REQUEST_STATUS_VALUES
)


class RoutingPrefixEntry(Base):
    """Ephemeral per-turn conversation prefix state for the routing runtime.

    Keyed by the routing service's chain hash of one served conversation
    prefix. Holds only hashes, identifiers, and provider-counted token
    totals — never message content — so rows are written even for ZDR
    routers. Warmth data is stale past the provider prompt cache TTL
    (~5 minutes); conversation identity remains usable until the
    conversation lookback, after which rows are removed opportunistically.
    """

    __tablename__ = "routing_prefix_entries"
    __table_args__ = (
        Index("ix_routing_prefix_entries_updated_at", "updated_at"),
        Index("ix_routing_prefix_entries_conversation_id", "conversation_id"),
        Index("ix_routing_prefix_entries_loose_prefix_hash", "loose_prefix_hash"),
    )

    prefix_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    # Client-durable hash tier for conversation identity: same chain position
    # hashed without reasoning payloads, item ids, or provider-specific
    # canonicalization, so echo-mutating clients still match. NULL on entries
    # written before the loose tier existed.
    loose_prefix_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    router_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # Execution provider that wrote the cache entry; nullable for legacy rows.
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Selector recommendation for the next request. ``model`` remains the
    # provider that actually served this turn and owns the cache metadata.
    next_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_reasoning_effort: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_depth: Mapped[int] = mapped_column(Integer, nullable=False)
    # Exact serving-provider-visible block depth used for provider-cache
    # lookback. NULL on entries written before provider-aware accounting.
    provider_block_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Strict-chain depth of the provider input represented by prompt_tokens.
    # The entry's primary hash may extend through the output for conversation
    # identity. NULL on entries written before split anchor accounting.
    prompt_anchor_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    benchmark_replay_depth: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    tool_choice_fp: Mapped[str] = mapped_column(Text, nullable=False)
    response_format_fp: Mapped[str] = mapped_column(Text, nullable=False)
    # Effective reasoning bucket the serving request ran with ("off" groups
    # omitted/off payloads). Effort-keyed provider caches keep one warm
    # partition per bucket; NULL on entries written before buckets existed.
    reasoning_bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_turns_remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pending_lease_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_lease_reasoning_effort: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    pending_lease_turns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pending_lease_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_lease_output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_lease_decided_at_depth: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class CodingAgentRouter(Base):
    """The router one coding agent launched by `dari` uses in an organization.

    OpenCode, Pi, OpenClaw, Hermes Agent, and Antigravity CLI use the default router
    without a row; the other agents have a row once `dari` sets them up.
    """

    __tablename__ = "coding_agent_routers"

    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_coding_agent_routers_organization_id_organizations",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    coding_agent: Mapped[str] = mapped_column(Text, primary_key=True)
    router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_coding_agent_routers_router_id_model_routers",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ExperimentalRouter(Base):
    """A router an organization published as a template.

    `dari <agent> --router <flag>`, for any coding agent, copies the source
    router's configuration into a router in the caller's organization and
    launches on it.
    """

    __tablename__ = "experimental_routers"

    flag: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # After subscriptions, which API keys may serve a provider: the caller's
    # own key first, then Dari credits. Both off leaves subscriptions only.
    allow_byok: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    allow_managed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    source_router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_experimental_routers_source_router_id_model_routers",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    published_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_experimental_routers_published_by_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class RoutingSessionPin(Base):
    """The (model, reasoning effort) a session-pinned router holds for one key.

    A pin key is the harness session or agent identity, so each subagent holds
    its own pin. Rows are removed opportunistically once idle past retention.
    """

    __tablename__ = "routing_session_pins"
    __table_args__ = (Index("ix_routing_session_pins_updated_at", "updated_at"),)

    router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_routing_session_pins_router_id_model_routers",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    pin_key: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    reasoning_effort: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


ACTIVITY_INDEX_COLUMNS = [
    "id",
    "source_protocol",
    "router_id",
    "api_key_id",
    "attributed_user_id",
    "agent_session_id",
    "conversation_id",
    "selected_model",
    "selected_reasoning_effort",
    "selected_provider",
    "provider_key_source",
    "status",
    "request_kind",
    "model_switched",
    "prefix_warm_tokens",
    "provider_input_tokens",
    "provider_cache_read_tokens",
    "provider_cache_write_tokens",
    "provider_output_tokens",
    "provider_total_tokens",
    "provider_total_cost_usd",
    "provider_pricing_known",
    "provider_latency_ms",
    "benchmark_model_id",
    "benchmark_replay_cost_usd",
]


class RoutingRequest(Base):
    """One inference request served by the routing runtime.

    One wide row per request: request metadata, the selector run
    (``selector_*`` columns), the provider execution (``provider_*``
    columns), and internal object-store keys for the stored payload blobs.
    Log/billing row: org and router FKs use ON DELETE SET NULL so rows
    outlive resource deletion; raw identifiers live in ``metadata_json``.
    """

    __tablename__ = "routing_requests"
    __table_args__ = (
        CheckConstraint(
            f"status in ({ROUTING_REQUEST_STATUS_SQL})",
            name="ck_routing_requests_status_valid",
        ),
        CheckConstraint(
            "(billing_terminal_outcome IS NULL AND billing_provider_attempts IS NULL) OR "
            "(billing_terminal_outcome IS NOT NULL AND billing_provider_attempts IS NOT NULL)",
            name="ck_routing_requests_billing_facts_coherent",
        ),
        CheckConstraint(
            "billing_terminal_outcome IS NULL OR billing_terminal_outcome in "
            f"({', '.join(repr(value) for value in ROUTING_BILLING_TERMINAL_OUTCOME_VALUES)})",
            name="ck_routing_requests_billing_terminal_outcome_valid",
        ),
        UniqueConstraint("request_id", name="uq_routing_requests_request_id"),
        Index(
            "ix_routing_requests_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
        Index(
            "ix_routing_requests_router_id_created_at",
            "router_id",
            "created_at",
        ),
        Index(
            "ix_routing_requests_api_key_id_created_at",
            "api_key_id",
            "created_at",
        ),
        Index(
            "ix_routing_requests_org_attributed_user_created_at",
            "organization_id",
            "attributed_user_id",
            "created_at",
        ),
        Index(
            "ix_routing_requests_organization_protocol_received_at",
            "organization_id",
            "source_protocol",
            "received_at",
        ),
        Index("ix_routing_requests_conversation_id", "conversation_id"),
        Index("ix_routing_requests_agent_session_id", "agent_session_id"),
        # Activity's aggregates read only this index (an index-only scan),
        # never the wide rows. Every column they group, filter, or sum is in
        # it; a query that needs one more column reads the heap again.
        Index(
            "ix_routing_requests_activity",
            "organization_id",
            "received_at",
            postgresql_include=ACTIVITY_INDEX_COLUMNS,
        ),
        # Activity's conversation key, for a conversation's steps in any range.
        Index(
            "ix_routing_requests_conversation_key",
            "organization_id",
            text(
                "coalesce(nullif(agent_session_id, ''), nullif(conversation_id, ''), id)"
            ),
            "received_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_requests_organization_id_organizations",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    router_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_routing_requests_router_id_model_routers",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    api_key_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organization_api_keys.id",
            name="fk_routing_requests_api_key_id_organization_api_keys",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    attributed_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_routing_requests_attributed_user_id_users",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    request_id: Mapped[str] = mapped_column(Text, nullable=False)
    billing_terminal_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    billing_provider_attempts: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True).with_variant(JSON(none_as_null=True), "sqlite"),
        nullable=True,
    )
    client_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_protocol: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Stable harness session identity. Unlike conversation_id, this excludes
    # the transcript prefix and therefore survives context compaction.
    agent_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    prefix_match_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prefix_warm_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Hash of the prefix entry this request created (history + our reply);
    # NULL when no entry was written. Enables offline chain-linkage analysis.
    prefix_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream: Mapped[bool] = mapped_column(Boolean, nullable=False)
    zdr: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Scrubbed, truncated provider/selector error detail; failed requests have
    # no response blob, so this is their only durable diagnostic. NULL under
    # ZDR (provider errors can echo request content).
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False)
    has_tools: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Kept inert for one rollout because migrations run before the API and
    # routing services deploy. A client default lets new code stop setting it
    # explicitly without breaking old revisions that still read the column.
    legacy_routing_instructions_present: Mapped[bool] = mapped_column(
        "instructions_present",
        Boolean,
        nullable=False,
        default=False,
    )
    # Content-free request shape (message roles, option values, tool counts);
    # written even for ZDR routers, where it is the only request context left.
    request_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    selected_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set at ingest when this step's model differs from the previous step's in
    # the same context run, so the sessions list sums a column instead of
    # replaying every step in its window.
    model_switched: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    selected_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    # decision_details' selected_reasoning_effort: the thinking level that
    # served the step, as a column Activity's index can carry.
    selected_reasoning_effort: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_key_source: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Internal object-store locations for stored payloads; all NULL for ZDR
    # routers. Never exposed through public APIs.
    blob_bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Versioned normalized representation stored at request_blob_key. NULL
    # when no request blob is retained (including ZDR traffic).
    request_blob_format: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    selector_prompt_blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    selector_output_blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Selector run (NULL when the request failed before/at selection).
    # The list-valued JSON columns hold a {"_truncated": ...} dict sentinel
    # instead when the ingested value exceeded the column size bound; readers
    # must check the shape before iterating.
    selector_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    selector_candidate_models: Mapped[list[Any] | dict[str, Any] | None] = (
        mapped_column(JSON_TYPE, nullable=True)
    )
    selector_evals: Mapped[list[dict[str, Any]] | dict[str, Any] | None] = (
        mapped_column(JSON_TYPE, nullable=True)
    )
    selector_cost_estimates: Mapped[list[dict[str, Any]] | dict[str, Any] | None] = (
        mapped_column(JSON_TYPE, nullable=True)
    )
    selector_previous_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    selector_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    selector_input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    selector_cache_read_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    selector_cache_write_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    selector_output_tokens: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    selector_input_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    selector_cache_read_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    selector_cache_write_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    selector_output_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    selector_total_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    selector_pricing_known: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Strategy-tagged decision metadata; free-form JSON so richer routing
    # audit data can be added without a migration. Selector decision facts
    # live in the selector_* columns.
    decision_details: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )

    # Provider execution (NULL when no provider call happened).
    provider_stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    provider_total_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    provider_input_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    provider_cache_read_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    provider_cache_write_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    provider_output_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    provider_total_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    provider_pricing_known: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    benchmark_replay_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    benchmark_replay_raw_cost_usd: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    benchmark_model_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    benchmark_estimator_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    benchmark_input_rate_usd_per_mtok: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    benchmark_cached_input_rate_usd_per_mtok: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    benchmark_cache_write_rate_usd_per_mtok: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )
    benchmark_output_rate_usd_per_mtok: Mapped[Any | None] = mapped_column(
        COST_DECIMAL, nullable=True
    )

    selector_latency_ms: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    provider_latency_ms: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    total_latency_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )


class RoutingToolSkillEvent(Base):
    """One named tool call, proven skill use, or observed skill load."""

    __tablename__ = "routing_tool_skill_events"
    __table_args__ = (
        CheckConstraint(
            "event_type in ('tool_call', 'skill_use', 'skill_load')",
            name="ck_routing_tool_skill_events_type_valid",
        ),
        CheckConstraint(
            "evidence_source in "
            "('model_tool_call', 'skill_content_injection', "
            "'skill_command_expansion', 'skill_tool_activation', "
            "'skill_file_read')",
            name="ck_routing_tool_skill_events_source_valid",
        ),
        CheckConstraint(
            "(event_type = 'skill_load') = (evidence_source = 'skill_file_read')",
            name="ck_routing_tool_skill_events_load_source_pair",
        ),
        CheckConstraint(
            "ordinal >= 0",
            name="ck_routing_tool_skill_events_ordinal_nonnegative",
        ),
        UniqueConstraint(
            "routing_request_id",
            "ordinal",
            name="uq_routing_tool_skill_events_request_ordinal",
        ),
        Index(
            "ix_routing_tool_skill_events_type_capability",
            "event_type",
            "capability_id",
        ),
        Index(
            "ix_routing_tool_skill_events_type_observed_name",
            "event_type",
            "observed_name",
        ),
        Index(
            "ix_routing_tool_skill_events_exchange_context_call",
            "exchange_context_hash",
            "tool_call_id",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    routing_request_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name="fk_routing_tool_skill_events_request_id_routing_requests",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    tool_call_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    exchange_context_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    capability_id: Mapped[str] = mapped_column(Text, nullable=False)
    observed_name: Mapped[str] = mapped_column(Text, nullable=False)
    skill_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_source: Mapped[str] = mapped_column(Text, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)


class RoutingToolResultObservation(Base):
    """One result returned by a harness for a protocol-visible tool call."""

    __tablename__ = "routing_tool_result_observations"
    __table_args__ = (
        CheckConstraint(
            "ordinal >= 0",
            name="ck_routing_tool_result_observations_ordinal_nonnegative",
        ),
        UniqueConstraint(
            "routing_request_id",
            "ordinal",
            name="uq_routing_tool_result_observations_request_ordinal",
        ),
        Index(
            "ix_routing_tool_result_observations_exchange_context_call",
            "exchange_context_hash",
            "tool_call_id",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    routing_request_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name=("fk_routing_tool_result_observations_request_id_routing_requests"),
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    tool_call_id: Mapped[str] = mapped_column(Text, nullable=False)
    exchange_context_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)


class RoutingGitEvent(Base):
    """A GitHub pull request, push, or commit an agent session made.

    The gateway reads pull requests and pushes from a step's own tool
    results: a pull request it opened (``gh pr create``) or ran ``gh pr`` on,
    or a branch it pushed. The Dari CLI's git hook reports commits, with no
    step. Activity links each agent session to its pull requests from these.
    """

    __tablename__ = "routing_git_events"
    # Activity reads a page's sessions' events, then those on their
    # repositories' branches and pull requests.
    __table_args__ = (
        Index(
            "ix_routing_git_events_organization_session",
            "organization_id",
            "agent_session_id",
        ),
        Index(
            "ix_routing_git_events_organization_repository",
            "organization_id",
            "repository",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_git_events_organization_id_organizations",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    # The step whose tool output showed it; none for a reported commit.
    routing_request_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name="fk_routing_git_events_routing_request_id_routing_requests",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    )
    # The agent session, as ``routing_requests`` stamps it.
    source_protocol: Mapped[str] = mapped_column(Text, nullable=False)
    agent_session_id: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    # ``opened``, ``referenced``, ``push``, or ``commit``.
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # ``owner/name``, lowercased: GitHub names are case-insensitive.
    repository: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)


class RoutingRequestText(Base):
    """The text a retained step adds to its conversation, for trace search.

    The routing service writes the model's previous reply and the person's
    new message, read from the step's retained request; Activity's
    conversation search matches substrings of it through the trigram index.
    """

    __tablename__ = "routing_request_texts"
    __table_args__ = (
        Index(
            "ix_routing_request_texts_text",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )

    routing_request_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name="fk_routing_request_texts_routing_request_id_routing_requests",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_routing_request_texts_organization_id_organizations",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)


class LinkApp(Base):
    """One app registered for Dari Link: an OAuth client.

    Its id is the OAuth client id. Users approve grants for it at the
    gateway's authorize endpoint, which redirects only to these URIs. A
    confidential client also proves ``client_secret_hash``'s secret at the
    token endpoint; a public client relies on PKCE alone.
    """

    __tablename__ = "link_apps"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # Null for an open registration (RFC 7591), which no one owns.
    organization_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_link_apps_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_link_apps_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False)
    # SHA-256 of a confidential client's secret; null for a public client.
    client_secret_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    # A disabled app is refused consent and tokens; its grants are revoked.
    disabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LinkBilling(Base):
    """An organization's Dari Link billing: the Stripe subscription that
    charges it each month for every user connected to its apps, and any terms
    a platform admin set for it in place of the standard ones.

    Stripe holds the card and the subscription; this mirrors its state. One
    row per organization, whose subscription is replaced when the
    organization subscribes again. A row with only terms has no subscription.
    """

    __tablename__ = "link_billing"

    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_link_billing_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        Text, nullable=True, unique=True
    )
    # Stripe's subscription status; None until the organization subscribes.
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    current_period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set by a platform admin; None means the standard terms.
    free_users_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_per_user_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class LinkGrant(Base):
    """One user's approval for a Dari Link app to route on chosen subscriptions.

    The grant routes through its organization's default router on only the
    user's subscriptions in ``credential_ids``. It holds the SHA-256 of its
    one-time code until the code is redeemed; its tokens are ``LinkToken``
    rows. Revoking it stops every one of them at once.
    """

    __tablename__ = "link_grants"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    app_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "link_apps.id",
            name="fk_link_grants_app_id_link_apps",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_link_grants_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_link_grants_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    credential_ids: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False)
    code_hash: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    code_challenge: Mapped[str | None] = mapped_column(Text, nullable=True)
    redirect_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Who ended the grant: the user, the app, or refresh-token reuse.
    revoked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The most tokens the app may use per rolling window, across the grant:
    # ``[{"window_minutes": 300 | 10080, "max_tokens": int}]``; None for no limit.
    budget: Mapped[list[dict[str, int]] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    # The most the grant may spend on each of its plans and keys a calendar
    # month: ``[{"credential_id": str, "monthly_usd": float}]``.
    credential_limits: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    # A personal endpoint's name; its app is the built-in personal app.
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Whether the grant's requests keep their content; when false they are
    # stored with zero data retention.
    save_history: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class LinkToken(Base):
    """One token of a Dari Link grant, stored as its SHA-256.

    An ``access`` token lives until ``expires_at``, whatever is issued after
    it. A ``refresh`` token does not expire; a public client's is rotated
    (``rotated_at``) when used. A ``child`` token serves only the models in
    ``pins`` (``[{"model", "thinking"}]``, ``thinking`` null when not pinned)
    and labels its requests with ``tags``.
    """

    __tablename__ = "link_tokens"
    __table_args__ = (
        CheckConstraint(
            "kind in ('access', 'refresh', 'child', 'key')",
            name="ck_link_tokens_kind_valid",
        ),
    )

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    grant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "link_grants.id",
            name="fk_link_tokens_grant_id_link_grants",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pins: Mapped[list[dict[str, str | None]] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    tags: Mapped[dict[str, str] | None] = mapped_column(JSON_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class LinkUsage(Base):
    """What one Dari Link request used, readable back by the grant's app.

    Token counts share one meaning across protocols: ``input_tokens`` excludes
    cache reads and writes. ``tags`` are the request's X-Dari-Tags plus its
    child token's tags.
    """

    __tablename__ = "link_usage"
    __table_args__ = (
        Index("ix_link_usage_grant_id_received_at", "grant_id", "received_at"),
    )

    routing_request_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "routing_requests.id",
            name="fk_link_usage_routing_request_id_routing_requests",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    grant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "link_grants.id",
            name="fk_link_usage_grant_id_link_grants",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    thinking: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[dict[str, str]] = mapped_column(JSON_TYPE, nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # What the request cost in US dollars (a plan's at API prices), and the
    # plan or key that served it, which the grant's monthly limits count.
    cost_usd: Mapped[Any | None] = mapped_column(COST_DECIMAL, nullable=True)
    credential_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class LinkDevice(Base):
    """A computer a user paired to Dari Link: their own local Dari gateway.

    Its id is the gateway's id. The computer keeps a WebSocket open to the
    Link relay, which serves Link requests for the plans on it; the plans'
    tokens never leave it. ``token_hash`` is the SHA-256 of the device token
    pairing issued; a gateway signed in with the user's Dari key has none.
    Online means ``connected`` and seen within the last 75 seconds.
    """

    __tablename__ = "link_devices"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_link_devices_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    # What the computer calls itself, such as "Ada's MacBook"; it reports this
    # on every connection.
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # The user's own name for it, shown instead of ``name`` when set.
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    platform: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_hash: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    connected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # The relay connection that holds the computer now, so one that closes
    # after the computer reconnected elsewhere does not mark it disconnected.
    connection_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    # Unpaired: its token and connection are refused, and its plans serve nothing.
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LinkDevicePlan(Base):
    """One plan on a paired computer, as the computer last reported it.

    Grants name it by ``id`` among their ``credential_ids``, and its usage
    rows by ``credential_id``; the id stays the same for the same plan
    (``local_id``) on the same computer. A plan the computer stops reporting
    is marked deleted.
    """

    __tablename__ = "link_device_plans"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "local_id", name="uq_link_device_plans_device_local_id"
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    device_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "link_devices.id",
            name="fk_link_device_plans_device_id_link_devices",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_link_device_plans_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    # The plan's id on the computer.
    local_id: Mapped[str] = mapped_column(Text, nullable=False)
    # The kind of plan, such as ``openai_codex``.
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    unavailable_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The quota windows it last reported:
    # ``[{"model_family"?, "minutes", "utilization", "resets_at"}]``.
    usage: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, server_default=text("'[]'")
    )
    # When the computer last served a request on it, as it reported.
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LinkDevicePairing(Base):
    """A one-time code that pairs a computer to a user, stored as its SHA-256.

    The Link pages make one for a signed-in user; the computer redeems it
    once, before ``expires_at``, for its device token.
    """

    __tablename__ = "link_device_pairings"

    code_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_link_device_pairings_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    redeemed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The computer that redeemed it.
    device_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "link_devices.id",
            name="fk_link_device_pairings_device_id_link_devices",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
