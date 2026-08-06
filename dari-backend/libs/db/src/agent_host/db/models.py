"""ORM models for durable Agent Host resources."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SQLEnum,
    ForeignKey,
    ForeignKeyConstraint,
    Float,
    Index,
    Integer,
    JSON,
    Numeric,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    MessageStatus,
    OrganizationApiKeyKind,
    OrganizationRole,
    SessionBatchStatus,
    SessionSandboxStatus,
    SessionStatus,
    StorageBindingProvider,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageProvider,
)

from .base import Base

JSON_TYPE = JSONB().with_variant(JSON(), "sqlite")
MESSAGE_STATUS_VALUES = tuple(status.value for status in MessageStatus)
MESSAGE_STATUS_SQL = ", ".join(f"'{status}'" for status in MESSAGE_STATUS_VALUES)
SESSION_STATUS_VALUES = tuple(status.value for status in SessionStatus)
SESSION_STATUS_SQL = ", ".join(f"'{status}'" for status in SESSION_STATUS_VALUES)
SESSION_BATCH_STATUS_VALUES = tuple(status.value for status in SessionBatchStatus)
SESSION_BATCH_STATUS_SQL = ", ".join(
    f"'{status}'" for status in SESSION_BATCH_STATUS_VALUES
)
SESSION_SANDBOX_STATUS_VALUES = tuple(status.value for status in SessionSandboxStatus)
SESSION_SANDBOX_STATUS_SQL = ", ".join(
    f"'{status}'" for status in SESSION_SANDBOX_STATUS_VALUES
)
SESSION_SANDBOX_STATUS_ENUM = SQLEnum(
    SessionSandboxStatus,
    name="session_sandbox_status",
    native_enum=False,
    values_callable=lambda statuses: [status.value for status in statuses],
)
# Earlier migrations created execution_backend_provider columns as VARCHAR(7)
# because a retired DAYTONA enum label was present. Keep that deployed width while
# persisting the current StrEnum values (for example, "e2b") instead of names.
EXECUTION_BACKEND_PROVIDER_ENUM = SQLEnum(
    ExecutionBackendProvider,
    name="execution_backend_provider",
    native_enum=False,
    values_callable=lambda providers: [provider.value for provider in providers],
    length=7,
)


class User(Base):
    """One Dari user mirrored from Supabase Auth."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    supabase_user_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Canonical inbox key (gmail dots/plus-suffix stripped) used to dedup the
    # one-time trial credit across alias accounts of the same physical inbox.
    trial_email_key: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        index=True,
    )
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
    outstanding_message_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        server_default=text("3"),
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
    storage_bindings: Mapped[list["StorageBinding"]] = relationship(
        back_populates="organization",
        foreign_keys="StorageBinding.organization_id",
    )
    agents: Mapped[list["Agent"]] = relationship(
        back_populates="organization",
        foreign_keys="Agent.organization_id",
    )
    source_snapshots: Mapped[list["SourceSnapshot"]] = relationship(
        back_populates="organization",
        foreign_keys="SourceSnapshot.organization_id",
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="organization",
        foreign_keys="Session.organization_id",
    )
    session_batches: Mapped[list["SessionBatch"]] = relationship(
        back_populates="organization",
        foreign_keys="SessionBatch.organization_id",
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


class RouterTemplate(Base):
    """One platform-admin-authored router configuration template."""

    __tablename__ = "router_templates"
    __table_args__ = (Index("ix_router_templates_published_at", "published_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_router_templates_created_by_user_id_users",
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
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_by_user: Mapped[User] = relationship(foreign_keys=[created_by_user_id])


class ModelRouter(Base):
    """One org-scoped model router configuration."""

    __tablename__ = "model_routers"
    __table_args__ = (
        CheckConstraint(
            "routing_strategy in ('slm', 'custom')",
            name="ck_model_routers_routing_strategy_values",
        ),
        CheckConstraint(
            "primary_retries between 0 and 5",
            name="ck_model_routers_primary_retries_range",
        ),
        CheckConstraint(
            "(provider_keys_ciphertext IS NULL) = (provider_keys_kms_key_name IS NULL)",
            name="ck_model_routers_provider_credentials_complete",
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
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    provider_names: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False)
    provider_keys_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_keys_kms_key_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    routing_strategy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="slm"
    )
    custom_config_json: Mapped[dict[str, Any] | None] = mapped_column(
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
    speculative_routing: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    primary_retries: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    model_fallback_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    fallback_requires_different_provider: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    personal_oauth_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    personal_oauth_fallback_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    eval_score_imputation: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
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
    eval_imports: Mapped[list["ModelRouterEvalImport"]] = relationship(
        back_populates="router",
        foreign_keys="ModelRouterEvalImport.router_id",
        order_by="ModelRouterEvalImport.row_index",
    )
    enabled_model_links: Mapped[list["ModelRouterEnabledModel"]] = relationship(
        back_populates="router",
        cascade="all, delete-orphan",
        foreign_keys="ModelRouterEnabledModel.router_id",
        order_by="ModelRouterEnabledModel.row_index",
        passive_deletes=True,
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
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    fast_mode: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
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
    router_imports: Mapped[list["ModelRouterEvalImport"]] = relationship(
        back_populates="eval",
        foreign_keys="ModelRouterEvalImport.eval_id",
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


class ModelRouterEvalImport(Base):
    """One eval scorecard imported into a router."""

    __tablename__ = "model_router_eval_imports"
    __table_args__ = (
        CheckConstraint(
            "row_index >= 0", name="ck_model_router_eval_imports_row_index_nonnegative"
        ),
        UniqueConstraint(
            "router_id",
            "row_index",
            name="uq_model_router_eval_imports_router_id_row_index",
        ),
        Index("ix_model_router_eval_imports_eval_id", "eval_id"),
    )

    router_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "model_routers.id",
            name="fk_model_router_eval_imports_router_id_model_routers",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    eval_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "evals.id",
            name="fk_model_router_eval_imports_eval_id_evals",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    router: Mapped[ModelRouter] = relationship(
        back_populates="eval_imports",
        foreign_keys=[router_id],
    )
    eval: Mapped[Eval] = relationship(
        back_populates="router_imports",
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
            "uq_organization_credit_grants_initial_trial",
            "organization_id",
            unique=True,
            postgresql_where=text(
                "source_type = 'system' AND source_id = 'initial_trial'"
            ),
            sqlite_where=text("source_type = 'system' AND source_id = 'initial_trial'"),
        ),
        Index(
            "uq_organization_credit_grants_trial_email_key",
            "trial_email_key",
            unique=True,
            postgresql_where=text(
                "source_type = 'system' AND source_id = 'initial_trial' "
                "AND trial_email_key IS NOT NULL"
            ),
            sqlite_where=text(
                "source_type = 'system' AND source_id = 'initial_trial' "
                "AND trial_email_key IS NOT NULL"
            ),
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
    # Canonical inbox key captured at grant time. Immutable once written, so a
    # later email change on the user cannot un-burn the inbox for the one-time
    # trial; the partial unique index above enforces one trial per key.
    trial_email_key: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class StorageBinding(Base):
    """One org-scoped customer storage binding."""

    __tablename__ = "storage_bindings"
    __table_args__ = (
        CheckConstraint("bucket <> ''", name="ck_storage_bindings_bucket_non_empty"),
        CheckConstraint(
            "base_prefix <> ''",
            name="ck_storage_bindings_base_prefix_non_empty",
        ),
        CheckConstraint(
            "service_account_key_credential_name <> ''",
            name="ck_storage_bindings_sa_key_credential_non_empty",
        ),
        CheckConstraint("name <> ''", name="ck_storage_bindings_name_non_empty"),
        UniqueConstraint(
            "organization_id",
            "name",
            name="uq_storage_bindings_organization_id_name",
        ),
        Index(
            "ix_storage_bindings_organization_id_updated_at",
            "organization_id",
            "updated_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_storage_bindings_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    provider: Mapped[StorageBindingProvider] = mapped_column(
        SQLEnum(
            StorageBindingProvider,
            name="storage_binding_provider",
            native_enum=False,
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    base_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    service_account_key_credential_name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    created_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_storage_bindings_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    updated_by_user_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_storage_bindings_updated_by_user_id_users",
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
        back_populates="storage_bindings",
        foreign_keys=[organization_id],
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="storage_binding",
        foreign_keys="Session.storage_binding_id",
    )


class Agent(Base):
    """Hosted agent definition with one stable public handle."""

    __tablename__ = "agents"
    __table_args__ = (
        Index(
            "ix_agents_organization_name_normalized",
            "organization_id",
            "name_normalized",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_agents_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    active_version_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "versions.id",
            name="fk_agents_active_version_id_versions",
            ondelete="RESTRICT",
            use_alter=True,
        ),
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
    publish_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default="ready",
    )
    publish_failure_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    organization: Mapped[Organization] = relationship(
        back_populates="agents",
        foreign_keys=[organization_id],
    )
    versions: Mapped[list["Version"]] = relationship(
        back_populates="agent",
        foreign_keys="Version.agent_id",
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="agent",
        foreign_keys="Session.agent_id",
    )
    webhook: Mapped["AgentWebhook | None"] = relationship(
        back_populates="agent",
        uselist=False,
    )
    active_version: Mapped["Version | None"] = relationship(
        foreign_keys=[active_version_id],
        post_update=True,
    )

    @validates("name")
    def _set_normalized_name(self, key: str, value: str) -> str:
        self.name_normalized = value
        return value


class AgentWebhook(Base):
    """One agent-level webhook endpoint and event subscription config."""

    __tablename__ = "agent_webhooks"

    agent_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "agents.id",
            name="fk_agent_webhooks_agent_id_agents",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    webhook_url: Mapped[str] = mapped_column(Text, nullable=False)
    event_types: Mapped[list[str]] = mapped_column(
        JSON_TYPE,
        nullable=False,
        server_default=text("'[\"tool.call_requested\"]'"),
    )
    signing_secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    signing_secret_key_name: Mapped[str] = mapped_column(Text, nullable=False)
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

    agent: Mapped[Agent] = relationship(
        back_populates="webhook",
        foreign_keys=[agent_id],
    )


class SourceSnapshot(Base):
    """Immutable uploaded source archive for a publish."""

    __tablename__ = "source_snapshots"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_source_snapshots_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    status: Mapped[SourceSnapshotStatus] = mapped_column(
        SQLEnum(
            SourceSnapshotStatus,
            name="source_snapshot_status",
            native_enum=False,
        ),
        nullable=False,
    )
    storage_provider: Mapped[StorageProvider] = mapped_column(
        SQLEnum(StorageProvider, name="storage_provider", native_enum=False),
        nullable=False,
    )
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    archive_format: Mapped[ArchiveFormat] = mapped_column(
        SQLEnum(ArchiveFormat, name="archive_format", native_enum=False),
        nullable=False,
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    archive_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[SourceSnapshotOrigin] = mapped_column(
        SQLEnum(
            SourceSnapshotOrigin,
            name="source_snapshot_origin",
            native_enum=False,
        ),
        nullable=False,
    )
    git_commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_dirty: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ci_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    ci_run_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    ci_run_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    created_by_api_key_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organization_api_keys.id",
            name="fk_source_snapshots_created_by_api_key_id_organization_api_keys",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    uploaded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    publish_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    versions: Mapped[list["Version"]] = relationship(
        back_populates="source_snapshot",
        foreign_keys="Version.source_snapshot_id",
    )
    organization: Mapped[Organization] = relationship(
        back_populates="source_snapshots",
        foreign_keys=[organization_id],
    )

    __table_args__ = (Index("ix_source_snapshots_status", "status"),)


class Version(Base):
    """Immutable published version of an agent."""

    __tablename__ = "versions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "agents.id", name="fk_versions_agent_id_agents", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    source_snapshot_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "source_snapshots.id",
            name="fk_versions_source_snapshot_id_source_snapshots",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    source_bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    runtime_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    created_by_api_key_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "organization_api_keys.id",
            name="fk_versions_created_by_api_key_id_organization_api_keys",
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

    agent: Mapped[Agent] = relationship(
        back_populates="versions",
        foreign_keys=[agent_id],
    )
    source_snapshot: Mapped["SourceSnapshot | None"] = relationship(
        back_populates="versions",
        foreign_keys=[source_snapshot_id],
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="version",
        foreign_keys="Session.version_id",
    )
    session_sandboxes: Mapped[list["SessionSandbox"]] = relationship(
        back_populates="version",
        foreign_keys="SessionSandbox.version_id",
    )


class Session(Base):
    """Durable session pinned to one agent version."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({SESSION_STATUS_SQL})",
            name="ck_sessions_status_valid",
        ),
        CheckConstraint(
            f"last_message_status IS NULL OR last_message_status IN ({MESSAGE_STATUS_SQL})",
            name="ck_sessions_last_message_status_valid",
        ),
        CheckConstraint(
            "name IS NULL OR name <> ''",
            name="ck_sessions_name_non_empty",
        ),
        Index(
            "ix_sessions_organization_id_name",
            "organization_id",
            "name",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_sessions_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "agents.id", name="fk_sessions_agent_id_agents", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "versions.id", name="fk_sessions_version_id_versions", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    storage_binding_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "storage_bindings.id",
            name="fk_sessions_storage_binding_id_storage_bindings",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    llm_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    internet_access: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_sessions_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text(f"'{SessionStatus.IDLE.value}'"),
    )
    last_message_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "messages.id",
            name="fk_sessions_last_message_id_messages",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
        index=True,
    )
    last_message_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    organization: Mapped[Organization] = relationship(
        back_populates="sessions",
        foreign_keys=[organization_id],
    )
    agent: Mapped[Agent] = relationship(
        back_populates="sessions",
        foreign_keys=[agent_id],
    )
    version: Mapped[Version] = relationship(
        back_populates="sessions",
        foreign_keys=[version_id],
    )
    storage_binding: Mapped["StorageBinding | None"] = relationship(
        back_populates="sessions",
        foreign_keys=[storage_binding_id],
    )
    messages: Mapped[list["Message"]] = relationship(
        back_populates="session",
        foreign_keys="Message.session_id",
        order_by="Message.sequence_number",
    )
    session_events: Mapped[list["SessionEvent"]] = relationship(
        back_populates="session",
        foreign_keys="SessionEvent.session_id",
        order_by="SessionEvent.sequence_number",
    )
    runtime_state: Mapped["SessionRuntimeState | None"] = relationship(
        back_populates="session",
        foreign_keys="SessionRuntimeState.session_id",
        uselist=False,
    )
    runtime_secrets: Mapped[list["SessionSecret"]] = relationship(
        back_populates="session",
        foreign_keys="SessionSecret.session_id",
        order_by="SessionSecret.name",
    )
    session_sandbox: Mapped["SessionSandbox | None"] = relationship(
        back_populates="session",
        foreign_keys="SessionSandbox.session_id",
        uselist=False,
    )
    last_message: Mapped["Message | None"] = relationship(
        foreign_keys=[last_message_id],
        post_update=True,
    )
    batch_items: Mapped[list["SessionBatchItem"]] = relationship(
        back_populates="session",
        foreign_keys="SessionBatchItem.session_id",
    )


class SessionBatch(Base):
    """A client-created group of sessions tracked together."""

    __tablename__ = "session_batches"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({SESSION_BATCH_STATUS_SQL})",
            name="ck_session_batches_status_valid",
        ),
        Index(
            "ux_session_batches_organization_id_idempotency_key",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_session_batches_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "organizations.id",
            name="fk_session_batches_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "users.id",
            name="fk_session_batches_created_by_user_id_users",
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

    organization: Mapped[Organization] = relationship(
        back_populates="session_batches",
        foreign_keys=[organization_id],
    )
    items: Mapped[list["SessionBatchItem"]] = relationship(
        back_populates="batch",
        foreign_keys="SessionBatchItem.batch_id",
        order_by="SessionBatchItem.item_index",
    )


class SessionBatchItem(Base):
    """One requested session inside a session batch."""

    __tablename__ = "session_batch_items"
    __table_args__ = (
        CheckConstraint(
            "item_index >= 0",
            name="ck_session_batch_items_item_index_non_negative",
        ),
        CheckConstraint(
            f"status IN ({SESSION_BATCH_STATUS_SQL})",
            name="ck_session_batch_items_status_valid",
        ),
        UniqueConstraint(
            "batch_id",
            "item_index",
            name="uq_session_batch_items_batch_id_item_index",
        ),
        UniqueConstraint(
            "batch_id",
            "session_id",
            name="uq_session_batch_items_batch_id_session_id",
        ),
        Index("ix_session_batch_items_session_id", "session_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    batch_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "session_batches.id",
            name="fk_session_batch_items_batch_id_session_batches",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    item_index: Mapped[int] = mapped_column(Integer, nullable=False)
    session_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_batch_items_session_id_sessions",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    agent_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    version_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    llm_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    batch: Mapped[SessionBatch] = relationship(
        back_populates="items",
        foreign_keys=[batch_id],
    )
    session: Mapped["Session | None"] = relationship(
        back_populates="batch_items",
        foreign_keys=[session_id],
    )


class SessionSecret(Base):
    """One encrypted runtime secret scoped to a session."""

    __tablename__ = "session_secrets"
    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "name",
            name="uq_session_secrets_session_id_name",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_secrets_session_id_sessions",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    kms_key_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    session: Mapped[Session] = relationship(
        back_populates="runtime_secrets",
        foreign_keys=[session_id],
    )


class SessionSandbox(Base):
    """Durable provider-neutral sandbox lifecycle record for one session."""

    __tablename__ = "session_sandboxes"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({SESSION_SANDBOX_STATUS_SQL})",
            name="ck_session_sandboxes_status_valid",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_sandboxes_session_id_sessions",
            ondelete="RESTRICT",
        ),
        nullable=False,
        unique=True,
        index=True,
    )
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "versions.id",
            name="fk_session_sandboxes_version_id_versions",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    provider: Mapped[ExecutionBackendProvider] = mapped_column(
        EXECUTION_BACKEND_PROVIDER_ENUM,
        nullable=False,
    )
    status: Mapped[SessionSandboxStatus] = mapped_column(
        SESSION_SANDBOX_STATUS_ENUM,
        nullable=False,
    )
    provider_handle_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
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
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    session: Mapped["Session"] = relationship(
        back_populates="session_sandbox",
        foreign_keys=[session_id],
    )
    version: Mapped["Version"] = relationship(
        back_populates="session_sandboxes",
        foreign_keys=[version_id],
    )


class Message(Base):
    """One durable turn appended to a session."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({MESSAGE_STATUS_SQL})",
            name="ck_messages_status_valid",
        ),
        CheckConstraint("attempt >= 1", name="ck_messages_attempt_positive"),
        CheckConstraint(
            "sequence_number >= 1",
            name="ck_messages_sequence_number_positive",
        ),
        UniqueConstraint(
            "session_id",
            "sequence_number",
            name="uq_messages_session_id_sequence_number",
        ),
        Index("ix_messages_session_id_created_at", "session_id", "created_at"),
        Index(
            "ix_messages_status_run_lease_expires_at",
            "status",
            "run_lease_expires_at",
        ),
        Index(
            "ux_messages_one_running_per_session",
            "session_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id", name="fk_messages_session_id_sessions", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False)
    message_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSON_TYPE,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    run_lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    run_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    session: Mapped[Session] = relationship(
        back_populates="messages",
        foreign_keys=[session_id],
    )


class SessionEvent(Base):
    """One canonical durable event in a session's append-only ledger."""

    __tablename__ = "session_events"
    __table_args__ = (
        CheckConstraint(
            "sequence_number >= 1",
            name="ck_session_events_sequence_number_positive",
        ),
        Index("ix_session_events_session_id", "session_id"),
        Index(
            "ux_session_events_session_id_dedup_key",
            "session_id",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        UniqueConstraint(
            "session_id",
            "sequence_number",
            name="uq_session_events_session_id_sequence_number",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_events_session_id_sessions",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    message_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "messages.id",
            name="fk_session_events_message_id_messages",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    actor_type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    session: Mapped[Session] = relationship(
        back_populates="session_events",
        foreign_keys=[session_id],
    )


class SessionRuntimeState(Base):
    """Durable metadata for one session's runtime-owned artifacts."""

    __tablename__ = "session_runtime_states"
    __table_args__ = (
        CheckConstraint(
            "harness_kind <> ''",
            name="ck_session_runtime_states_harness_kind_non_empty",
        ),
    )

    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_runtime_states_session_id_sessions",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    harness_kind: Mapped[str] = mapped_column(Text, nullable=False)
    state_bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_schema_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="1",
    )
    state_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    session: Mapped[Session] = relationship(
        back_populates="runtime_state",
        foreign_keys=[session_id],
    )


class File(Base):
    """Uploaded file metadata stored by the platform."""

    __tablename__ = "files"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="ck_files_size_bytes_non_negative"),
        Index("ix_files_created_by_principal_id", "created_by_principal_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_principal_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


COST_EVENT_KIND_LLM_CALL = "llm_call"
COST_EVENT_KIND_E2B_SANDBOX_RUNTIME = "e2b_sandbox_runtime"
COST_EVENT_KIND_MODAL_SANDBOX_RUNTIME = "modal_sandbox_runtime"
COST_EVENT_KIND_VALUES = (
    COST_EVENT_KIND_LLM_CALL,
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
        Index("ix_cost_events_session_id", "session_id"),
        Index("ix_cost_events_message_id", "message_id"),
        Index("ix_cost_events_event_kind", "event_kind"),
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
    # All FKs use ON DELETE SET NULL so deleting an org / agent / session
    # preserves the billing row for retrospective accounting. The original
    # attribution can be reconstructed from `metadata_json` if needed.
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
    agent_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "agents.id",
            name="fk_cost_events_agent_id_agents",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    version_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "versions.id",
            name="fk_cost_events_version_id_versions",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    session_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_cost_events_session_id_sessions",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    message_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "messages.id",
            name="fk_cost_events_message_id_messages",
            ondelete="SET NULL",
        ),
        nullable=True,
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
    # Selector recommendation for the next request. ``model`` remains the
    # provider that actually served this turn and owns the cache metadata.
    next_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_reasoning_effort: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_depth: Mapped[int] = mapped_column(Integer, nullable=False)
    # Anthropic content-block position of the serving request's cache
    # breakpoint (its last user message), used for the lookback gate.
    block_depth: Mapped[int] = mapped_column(Integer, nullable=False)
    # Exact serving-provider-visible block depth. NULL on entries written
    # before provider-aware accounting; block_depth remains the rolling-
    # deployment-safe legacy convention.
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


class RoutingRequest(Base):
    """One chat-completions request served by the routing runtime.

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
    client_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_protocol: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    selected_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_key_source: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Internal object-store locations for stored payloads; all NULL for ZDR
    # routers. Never exposed through public APIs.
    blob_bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    """One named tool call or explicitly proven skill use within a request."""

    __tablename__ = "routing_tool_skill_events"
    __table_args__ = (
        CheckConstraint(
            "event_type in ('tool_call', 'skill_use')",
            name="ck_routing_tool_skill_events_type_valid",
        ),
        CheckConstraint(
            "evidence_source in "
            "('model_tool_call', 'chat_skill_loader_tool', "
            "'codex_explicit_injection', 'anthropic_skill_activation')",
            name="ck_routing_tool_skill_events_source_valid",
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
