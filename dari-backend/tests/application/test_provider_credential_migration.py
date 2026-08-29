"""Tests for the one-time provider credential migration script."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.db import (
    ModelRouter,
    ModelRouterProviderCredentialBinding,
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    RoutingModelCatalogEntry,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import InsecureTestCredentialCipher


_SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "migrate_provider_credentials.py"
)
_MODULE_NAME = "migrate_provider_credentials"
_spec = importlib.util.spec_from_file_location(_MODULE_NAME, _SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
_migration = importlib.util.module_from_spec(_spec)
sys.modules[_MODULE_NAME] = _migration
_spec.loader.exec_module(_migration)

migrate_provider_credentials = _migration.migrate_provider_credentials


NOW = datetime(2026, 8, 26, tzinfo=UTC)


async def _session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_organization(session) -> None:
    session.add_all(
        [
            User(
                id="usr_owner",
                supabase_user_id="sup_owner",
                email="owner@example.test",
                display_name="Owner",
                created_at=NOW,
            ),
            Organization(
                id="org_123",
                name="Migration Test",
                slug="migration-test",
                created_by_user_id="usr_owner",
                created_at=NOW,
            ),
            OrganizationMembership(
                organization_id="org_123",
                user_id="usr_owner",
                role=OrganizationRole.OWNER,
                created_at=NOW,
            ),
        ]
    )
    await session.flush()


async def _add_secret(
    session,
    cipher: InsecureTestCredentialCipher,
    *,
    credential_id: str,
    name: str,
    value: str,
) -> OrganizationCredential:
    record = OrganizationCredential(
        id=credential_id,
        organization_id="org_123",
        owner_user_id=None,
        scope="organization",
        name=name,
        credential_kind="secret",
        oauth_provider=None,
        ciphertext=await cipher.encrypt(value),
        kms_key_name=cipher.key_name,
        value_fingerprint=hashlib.sha256(value.encode()).hexdigest(),
        created_by_user_id="usr_owner",
        updated_by_user_id="usr_owner",
        created_at=NOW,
        updated_at=NOW,
        last_used_at=None,
        deleted_at=None,
    )
    session.add(record)
    await session.flush()
    return record


async def _add_legacy_router(
    session,
    cipher: InsecureTestCredentialCipher,
    *,
    router_id: str,
    credentials: object,
    deleted_at: datetime | None = None,
) -> ModelRouter:
    record = ModelRouter(
        id=router_id,
        organization_id="org_123",
        name="Legacy Router",
        is_default=False,
        provider_names=["amazon-bedrock", "anthropic", "openai"],
        provider_keys_ciphertext=await cipher.encrypt(json.dumps(credentials)),
        provider_keys_kms_key_name=cipher.key_name,
        created_by_user_id="usr_owner",
        created_at=NOW,
        updated_at=NOW,
        deleted_at=deleted_at,
    )
    session.add(record)
    await session.flush()
    return record


@pytest.mark.asyncio
async def test_provider_credential_migration_is_dry_run_safe_atomic_and_idempotent() -> (
    None
):
    engine, factory = await _session_factory()
    cipher = InsecureTestCredentialCipher()
    try:
        async with factory() as session:
            await _seed_organization(session)
            custom_credential = await _add_secret(
                session,
                cipher,
                credential_id="cred_custom",
                name="CUSTOM_GATEWAY_TOKEN",
                value="custom-secret",
            )
            existing_credential = await _add_secret(
                session,
                cipher,
                credential_id="cred_existing_xai",
                name="XAI_API_KEY",
                value="xai-secret",
            )
            unknown_credential = await _add_secret(
                session,
                cipher,
                credential_id="cred_unknown",
                name="DATABASE_URL",
                value="opaque-secret",
            )
            session.add(
                RoutingModelCatalogEntry(
                    catalog_entry_id="org_123:acme/model",
                    id="acme/model",
                    organization_id="org_123",
                    provider="acme-gateway",
                    provider_label="Acme Gateway",
                    display_name="Acme Model",
                    native_model_id="model",
                    base_url="https://models.example.test/v1",
                    credential_id=custom_credential.id,
                    api="openai-completions",
                    context_window=128_000,
                    supported_thinking_levels=None,
                    supports_managed_key=False,
                    input_cost_per_mtok=1.0,
                    output_cost_per_mtok=2.0,
                    cached_input_cost_per_mtok=None,
                    cache_write_cost_per_mtok=None,
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            sigv4 = {
                "type": "aws_sigv4",
                "access_key_id": "AKIAEXAMPLE",
                "secret_access_key": "aws-secret",
                "session_token": "aws-session",
                "region": "us-east-1",
            }
            router = await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_legacy",
                credentials={
                    "openai": {"source": "user", "key": "sk-openai"},
                    "amazon-bedrock": {"source": "user", "auth": sigv4},
                    "anthropic": {"source": "managed"},
                },
            )
            await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_existing_reference",
                credentials={
                    "xai": {
                        "source": "user",
                        "credential_id": existing_credential.id,
                    }
                },
            )
            deleted_router = await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_deleted",
                credentials={"fireworks": {"source": "user", "key": "deleted-secret"}},
                deleted_at=NOW,
            )
            await session.commit()

            preview = await migrate_provider_credentials(
                session,
                cipher=cipher,
            )
            assert preview.applied is False
            assert preview.errors == ()
            assert preview.routers_migrated == 2
            assert preview.credentials_created == 2
            assert preview.custom_model_credentials_typed == 1
            assert preview.generic_credentials_preserved == 1
            assert (
                await session.scalar(select(ModelRouterProviderCredentialBinding))
                is None
            )
            await session.refresh(custom_credential)
            assert custom_credential.provider is None

            applied = await migrate_provider_credentials(
                session,
                cipher=cipher,
                apply=True,
            )
            assert applied.applied is True
            assert applied.errors == ()
            assert applied.routers_verified == 2
            assert applied.bindings_written == 4
            await session.refresh(custom_credential)
            assert custom_credential.provider == "acme-gateway"
            assert custom_credential.auth_scheme == "api_key"
            await session.refresh(existing_credential)
            assert existing_credential.provider == "xai"
            await session.refresh(unknown_credential)
            assert unknown_credential.provider is None
            assert unknown_credential.auth_scheme == "api_key"

            bindings = list(
                await session.scalars(
                    select(ModelRouterProviderCredentialBinding)
                    .where(ModelRouterProviderCredentialBinding.router_id == router.id)
                    .order_by(ModelRouterProviderCredentialBinding.provider)
                )
            )
            assert [(row.provider, row.source) for row in bindings] == [
                ("amazon-bedrock", "credential"),
                ("anthropic", "managed"),
                ("openai", "credential"),
            ]
            assert (
                await session.scalar(
                    select(ModelRouterProviderCredentialBinding).where(
                        ModelRouterProviderCredentialBinding.router_id
                        == deleted_router.id
                    )
                )
                is None
            )
            migrated_credentials = {
                record.provider: record
                for record in await session.scalars(
                    select(OrganizationCredential).where(
                        OrganizationCredential.migration_key.is_not(None)
                    )
                )
            }
            assert set(migrated_credentials) == {"amazon-bedrock", "openai"}
            assert migrated_credentials["amazon-bedrock"].auth_scheme == "aws_sigv4"
            assert migrated_credentials["amazon-bedrock"].safe_metadata == {
                "region": "us-east-1"
            }
            aws_updated_at = migrated_credentials["amazon-bedrock"].updated_at
            await session.refresh(router)
            legacy_plaintext = await cipher.decrypt(
                router.provider_keys_ciphertext,
                key_name=router.provider_keys_kms_key_name,
            )
            assert "sk-openai" not in legacy_plaintext
            legacy_credentials = json.loads(legacy_plaintext)
            assert legacy_credentials["openai"]["credential_id"]
            assert legacy_credentials["amazon-bedrock"]["auth"] == sigv4

            rerun = await migrate_provider_credentials(
                session,
                cipher=cipher,
                apply=True,
            )
            assert rerun.applied is True
            assert rerun.errors == ()
            assert rerun.routers_migrated == 0
            assert rerun.routers_already_migrated == 2
            assert rerun.credentials_created == 0
            assert rerun.credentials_updated == 0
            assert rerun.bindings_written == 0
            await session.refresh(migrated_credentials["amazon-bedrock"])
            assert migrated_credentials["amazon-bedrock"].updated_at == aws_updated_at
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_provider_credential_migration_reports_malformed_rows_without_writes() -> (
    None
):
    engine, factory = await _session_factory()
    cipher = InsecureTestCredentialCipher()
    try:
        async with factory() as session:
            await _seed_organization(session)
            generic = await _add_secret(
                session,
                cipher,
                credential_id="cred_generic",
                name="OPENAI_API_KEY",
                value="sk-existing",
            )
            await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_valid",
                credentials={"openai": {"source": "user", "key": "sk-valid"}},
            )
            malformed = await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_malformed",
                credentials={"openai": {"source": "user"}},
            )
            await session.commit()

            report = await migrate_provider_credentials(
                session,
                cipher=cipher,
                apply=True,
            )
            assert report.applied is False
            assert [
                (error.resource_type, error.resource_id) for error in report.errors
            ] == [("router", malformed.id)]
            assert (
                await session.scalar(select(ModelRouterProviderCredentialBinding))
                is None
            )
            assert (
                await session.scalar(
                    select(OrganizationCredential).where(
                        OrganizationCredential.migration_key.is_not(None)
                    )
                )
                is None
            )
            await session.refresh(generic)
            assert generic.provider is None
            assert generic.auth_scheme is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_provider_credential_migration_preserves_saved_bedrock_binding() -> None:
    engine, factory = await _session_factory()
    cipher = InsecureTestCredentialCipher()
    try:
        async with factory() as session:
            await _seed_organization(session)
            current_sigv4 = {
                "type": "aws_sigv4",
                "access_key_id": "AKIACURRENT",
                "secret_access_key": "current-secret",
                "session_token": "current-session",
                "region": "us-west-2",
            }
            saved = await _add_secret(
                session,
                cipher,
                credential_id="cred_saved_bedrock",
                name="BEDROCK_IAM",
                value=json.dumps(
                    current_sigv4,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
            saved.label = "Production Bedrock"
            saved.provider = "amazon-bedrock"
            saved.auth_scheme = "aws_sigv4"
            saved.safe_metadata = {"region": "us-west-2"}
            router = await _add_legacy_router(
                session,
                cipher,
                router_id="rtr_saved_bedrock",
                credentials={
                    "amazon-bedrock": {
                        "source": "user",
                        "auth": {
                            "type": "aws_sigv4",
                            "access_key_id": "AKIASTALE",
                            "secret_access_key": "stale-secret",
                            "region": "us-east-1",
                        },
                    }
                },
            )
            session.add(
                ModelRouterProviderCredentialBinding(
                    router_id=router.id,
                    provider="amazon-bedrock",
                    source="credential",
                    credential_id=saved.id,
                )
            )
            await session.commit()

            report = await migrate_provider_credentials(
                session,
                cipher=cipher,
                apply=True,
            )

            assert report.applied is True
            assert report.errors == ()
            assert report.credentials_created == 0
            assert report.bindings_written == 0
            assert report.routers_verified == 1
            binding = await session.get(
                ModelRouterProviderCredentialBinding,
                (router.id, "amazon-bedrock"),
            )
            assert binding is not None
            assert binding.credential_id == saved.id
            assert (
                await session.scalar(
                    select(OrganizationCredential).where(
                        OrganizationCredential.migration_key.is_not(None)
                    )
                )
                is None
            )
            await session.refresh(router)
            legacy_plaintext = await cipher.decrypt(
                router.provider_keys_ciphertext,
                key_name=router.provider_keys_kms_key_name,
            )
            assert (
                json.loads(legacy_plaintext)["amazon-bedrock"]["auth"] == current_sigv4
            )
    finally:
        await engine.dispose()
