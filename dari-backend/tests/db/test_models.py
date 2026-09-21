from sqlalchemy import CheckConstraint

from agent_host.db import (
    ModelRouter,
    ModelRouterEnabledModel,
    ModelRouterProviderCredentialBinding,
    Organization,
    OrganizationApiKey,
    OrganizationBillingSubscription,
    OrganizationCredential,
    OrganizationCreditGrant,
    OrganizationInvitation,
    OrganizationMembership,
    RoutingModelCatalogEntry,
    RoutingRequest,
    User,
    metadata,
)


def test_models_are_registered_with_metadata() -> None:
    assert Organization.__table__ is metadata.tables["organizations"]
    assert OrganizationApiKey.__table__ is metadata.tables["organization_api_keys"]
    assert (
        OrganizationBillingSubscription.__table__
        is metadata.tables["organization_billing_subscriptions"]
    )
    assert (
        OrganizationCredential.__table__ is metadata.tables["organization_credentials"]
    )
    assert (
        OrganizationCreditGrant.__table__
        is metadata.tables["organization_credit_grants"]
    )
    assert (
        OrganizationInvitation.__table__ is metadata.tables["organization_invitations"]
    )
    assert (
        OrganizationMembership.__table__ is metadata.tables["organization_memberships"]
    )
    assert ModelRouter.__table__ is metadata.tables["model_routers"]
    assert (
        ModelRouterEnabledModel.__table__
        is metadata.tables["model_router_enabled_models"]
    )
    assert (
        ModelRouterProviderCredentialBinding.__table__
        is metadata.tables["model_router_provider_credential_bindings"]
    )
    assert (
        RoutingModelCatalogEntry.__table__
        is metadata.tables["routing_model_catalog_entries"]
    )
    assert RoutingRequest.__table__ is metadata.tables["routing_requests"]
    assert User.__table__ is metadata.tables["users"]


def test_routing_requests_track_api_key_and_historical_user_attribution() -> None:
    table = RoutingRequest.__table__

    assert {"api_key_id", "attributed_user_id"} <= set(table.c.keys())
    assert {
        "ix_routing_requests_api_key_id_created_at",
        "ix_routing_requests_org_attributed_user_created_at",
    } <= {index.name for index in table.indexes}
    foreign_key_targets = {
        element.target_fullname
        for constraint in table.foreign_key_constraints
        for element in constraint.elements
    }
    assert "organization_api_keys.id" in foreign_key_targets
    assert "users.id" in foreign_key_targets


def test_api_key_attribution_requires_current_organization_membership() -> None:
    table = OrganizationApiKey.__table__
    attribution_constraint = next(
        constraint
        for constraint in table.foreign_key_constraints
        if constraint.name == "fk_organization_api_keys_attribution_membership"
    )

    assert [element.parent.name for element in attribution_constraint.elements] == [
        "organization_id",
        "attributed_to_user_id",
    ]
    assert [element.target_fullname for element in attribution_constraint.elements] == [
        "organization_memberships.organization_id",
        "organization_memberships.user_id",
    ]
    assert attribution_constraint.ondelete == "RESTRICT"


def test_organization_tables_track_memberships_invitations_and_api_keys() -> None:
    organization_table = Organization.__table__
    membership_table = OrganizationMembership.__table__
    invitation_table = OrganizationInvitation.__table__
    api_key_table = OrganizationApiKey.__table__
    credential_table = OrganizationCredential.__table__
    credit_grant_table = OrganizationCreditGrant.__table__
    user_table = User.__table__

    assert {
        "id",
        "supabase_user_id",
        "email",
        "display_name",
        "created_at",
    } == set(user_table.c.keys())
    assert {index.name for index in user_table.indexes} == {"ix_users_email"}
    assert user_table.c.supabase_user_id.unique is True

    assert {
        "id",
        "name",
        "slug",
        "created_by_user_id",
        "personal_owner_user_id",
        "created_at",
        "deleted_at",
    } == set(organization_table.c.keys())
    assert {
        "ix_organizations_created_by_user_id",
        "ix_organizations_slug",
    } <= {index.name for index in organization_table.indexes}

    assert {"organization_id", "user_id", "role", "created_at"} == set(
        membership_table.c.keys()
    )

    assert {
        "id",
        "organization_id",
        "email",
        "role",
        "invited_by_user_id",
        "created_at",
        "accepted_at",
        "revoked_at",
    } == set(invitation_table.c.keys())
    assert {index.name for index in invitation_table.indexes} == {
        "ix_organization_invitations_invited_by_user_id",
        "ix_organization_invitations_organization_id",
        "ix_organization_invitations_organization_id_email",
    }

    assert {
        "id",
        "organization_id",
        "label",
        "key_prefix",
        "key_hash",
        "key_kind",
        "created_by_user_id",
        "created_for_user_id",
        "attributed_to_user_id",
        "device_name",
        "last_used_at",
        "expires_at",
        "revoked_at",
        "created_at",
        "key_type",
    } == set(api_key_table.c.keys())
    assert {
        "ix_organization_api_keys_created_by_user_id",
        "ix_organization_api_keys_created_for_user_id",
        "ix_organization_api_keys_attributed_to_user_id",
        "ix_organization_api_keys_organization_id",
        "ix_organization_api_keys_organization_id_created_at",
    } <= {index.name for index in api_key_table.indexes}
    api_key_constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in api_key_table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    key_type_check = api_key_constraints["ck_organization_api_keys_key_type_valid"]
    assert "management" in key_type_check
    assert "routing" in key_type_check
    assert "full_access" not in key_type_check
    identity_check = api_key_constraints[
        "ck_organization_api_keys_user_identity_exclusive"
    ]
    assert "created_for_user_id IS NULL" in identity_check
    assert "attributed_to_user_id IS NULL" in identity_check
    assert {
        "id",
        "organization_id",
        "amount_usd",
        "grant_kind",
        "source_type",
        "source_id",
        "note",
        "created_by_user_id",
        "expires_at",
        "created_at",
        "deleted_at",
    } == set(credit_grant_table.c.keys())
    assert {
        "ix_organization_credit_grants_created_by_user_id",
        "ix_organization_credit_grants_organization_id",
        "ix_organization_credit_grants_organization_id_expires_at",
        "uq_organization_credit_grants_stripe_checkout_session",
        "uq_organization_credit_grants_stripe_invoice",
    } <= {index.name for index in credit_grant_table.indexes}
    assert {
        constraint.name
        for constraint in credit_grant_table.constraints
        if getattr(constraint, "name", None)
    } >= {
        "ck_organization_credit_grants_amount_positive",
        "ck_organization_credit_grants_grant_kind_non_empty",
    }

    assert {
        "id",
        "organization_id",
        "owner_user_id",
        "scope",
        "name",
        "label",
        "provider",
        "auth_scheme",
        "safe_metadata",
        "payload_version",
        "migration_key",
        "credential_kind",
        "oauth_provider",
        "ciphertext",
        "kms_key_name",
        "value_fingerprint",
        "created_by_user_id",
        "updated_by_user_id",
        "created_at",
        "updated_at",
        "last_used_at",
        "unavailable_until",
        "unavailable_reason",
        "deleted_at",
    } == set(credential_table.c.keys())
    assert {
        "ix_organization_credentials_created_by_user_id",
        "ix_organization_credentials_organization_id",
        "ix_organization_credentials_organization_id_updated_at",
        "ix_organization_credentials_organization_provider",
        "ix_organization_credentials_owner_user_id",
        "ix_organization_credentials_owner_user_id_updated_at",
        "ix_organization_credentials_updated_by_user_id",
        "uq_organization_credentials_organization_name",
        "uq_organization_credentials_user_name",
    } <= {index.name for index in credential_table.indexes}
    assert {
        constraint.name
        for constraint in credential_table.constraints
        if getattr(constraint, "name", None)
    } >= {
        "ck_organization_credentials_scope_owner",
        "uq_organization_credentials_migration_key",
    }


def test_router_provider_credential_bindings_enforce_source_references() -> None:
    table = ModelRouterProviderCredentialBinding.__table__

    assert {
        "router_id",
        "provider",
        "source",
        "credential_id",
        "created_at",
        "updated_at",
    } == set(table.c.keys())
    assert [column.name for column in table.primary_key.columns] == [
        "router_id",
        "provider",
    ]
    assert {index.name for index in table.indexes} == {
        "ix_model_router_provider_credentials_credential_id"
    }
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert set(checks) == {
        "ck_model_router_provider_credentials_source_reference",
        "ck_model_router_provider_credentials_source_values",
    }
    foreign_keys = {
        constraint.name: (constraint.elements[0].target_fullname, constraint.ondelete)
        for constraint in table.foreign_key_constraints
    }
    assert foreign_keys == {
        "fk_model_router_provider_credentials_router_id_model_routers": (
            "model_routers.id",
            "CASCADE",
        ),
        "fk_router_provider_credentials_credential_id": (
            "organization_credentials.id",
            "RESTRICT",
        ),
    }
