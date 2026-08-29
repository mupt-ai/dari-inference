"""Migrate legacy provider secrets to typed organization credentials.

Preview and verify all rows without writing:

    uv run python scripts/migrate_provider_credentials.py

Apply the migration atomically after reviewing the preview:

    uv run python scripts/migrate_provider_credentials.py --apply

The report contains identifiers and counts only. It never prints plaintext,
ciphertext, or credential fingerprints.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
import hashlib
import json
import os
import re

from google.cloud import kms
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    ModelRouter,
    ModelRouterProviderCredentialBinding,
    OrganizationCredential,
    RoutingModelCatalogEntry,
    build_async_engine,
    build_async_session_factory,
)
from agent_host.domain import generate_prefixed_id
from agent_host.execution import (
    GoogleKmsCredentialCipher,
    InsecureTestCredentialCipher,
)

from agent_host.application import CredentialCipher
from agent_host.application.routing import (
    _StoredProviderCredential,
    _dump_provider_credentials,
    _migrated_router_credential_name,
    _normalize_stored_provider_credentials,
    _parse_aws_sigv4_credential_payload,
    _serialize_aws_sigv4_credential_payload,
)
from agent_host.application.routing_model_catalog import provider_label


@dataclass(frozen=True, slots=True)
class ProviderCredentialMigrationError:
    resource_type: str
    resource_id: str
    message: str


@dataclass(frozen=True, slots=True)
class ProviderCredentialMigrationReport:
    dry_run: bool
    applied: bool
    credentials_scanned: int
    credentials_typed: int
    generic_credentials_preserved: int
    custom_model_credentials_typed: int
    routers_scanned: int
    routers_migrated: int
    routers_already_migrated: int
    bindings_written: int
    credentials_created: int
    credentials_updated: int
    routers_verified: int
    errors: tuple[ProviderCredentialMigrationError, ...]


@dataclass(slots=True)
class _CredentialMetadataPlan:
    record: OrganizationCredential
    provider: str | None
    auth_scheme: str
    label: str
    safe_metadata: dict[str, str]
    custom_model_reference: bool


@dataclass(slots=True)
class _MigratedCredentialPlan:
    migration_key: str
    organization_id: str
    router_id: str
    provider: str
    name: str
    label: str
    auth_scheme: str
    safe_metadata: dict[str, str]
    created_by_user_id: str
    plaintext: str = field(repr=False)
    record: OrganizationCredential | None = field(default=None, repr=False)
    needs_update: bool = field(default=False, repr=False)


@dataclass(slots=True)
class _BindingPlan:
    provider: str
    source: str
    credential_id: str | None = None
    migrated_credential: _MigratedCredentialPlan | None = field(
        default=None,
        repr=False,
    )
    legacy_credential: _StoredProviderCredential | None = field(
        default=None,
        repr=False,
    )


@dataclass(slots=True)
class _RouterPlan:
    record: ModelRouter = field(repr=False)
    bindings: tuple[_BindingPlan, ...]
    before_fingerprints: dict[str, str] = field(repr=False)
    bindings_need_write: bool
    legacy_needs_write: bool


_KNOWN_CREDENTIAL_PROVIDERS = {
    "ANTHROPIC_API_KEY": "anthropic",
    "FIREWORKS_API_KEY": "fireworks",
    "META_AI_API_KEY": "meta",
    "OPENAI_API_KEY": "openai",
}


def _provider_from_credential_name(name: str) -> str | None:
    known = _KNOWN_CREDENTIAL_PROVIDERS.get(name)
    if known is not None:
        return known
    if not name.endswith("_API_KEY"):
        return None
    candidate = name.removesuffix("_API_KEY").strip("_").lower().replace("_", "-")
    if not candidate or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", candidate) is None:
        return None
    return candidate


def _oauth_provider(record: OrganizationCredential) -> str | None:
    if record.oauth_provider == "openai_codex":
        return "openai"
    if record.oauth_provider == "anthropic_claude_code":
        return "anthropic"
    return None


def _fingerprint(provider: str, credential: _StoredProviderCredential) -> str:
    if credential.source == "managed":
        plaintext = "managed"
    elif credential.aws_sigv4 is not None:
        plaintext = _serialize_aws_sigv4_credential_payload(credential.aws_sigv4)
    elif credential.key is not None:
        plaintext = credential.key
    else:
        raise ValueError(
            f"Provider credential for {provider_label(provider)} has no resolvable value."
        )
    return hashlib.sha256(
        f"{provider}\0{credential.source}\0{plaintext}".encode("utf-8")
    ).hexdigest()


async def _resolved_credential(
    *,
    cipher: CredentialCipher,
    provider: str,
    stored: _StoredProviderCredential,
    credentials_by_id: dict[str, OrganizationCredential],
    organization_id: str,
) -> _StoredProviderCredential:
    if stored.credential_id is None:
        return stored
    record = credentials_by_id.get(stored.credential_id)
    if (
        record is None
        or record.scope != "organization"
        or record.organization_id != organization_id
        or record.deleted_at is not None
        or record.credential_kind != "secret"
    ):
        raise ValueError(
            f"Selected credential for {provider_label(provider)} is unavailable."
        )
    if record.provider is not None and record.provider != provider:
        raise ValueError(
            f"Credential {record.name} is not compatible with {provider_label(provider)}."
        )
    plaintext = await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
    if not plaintext.strip():
        raise ValueError(f"Credential {record.name} is empty.")
    if record.auth_scheme == "aws_sigv4":
        return _StoredProviderCredential(
            source="user",
            credential_id=record.id,
            aws_sigv4=_parse_aws_sigv4_credential_payload(plaintext),
        )
    return _StoredProviderCredential(
        source="user",
        key=plaintext.strip(),
        credential_id=record.id,
    )


async def _legacy_router_credentials(
    *,
    cipher: CredentialCipher,
    router: ModelRouter,
) -> tuple[dict[str, object], dict[str, _StoredProviderCredential]]:
    if router.provider_keys_ciphertext is None:
        normalized = {
            provider: _StoredProviderCredential(source="managed")
            for provider in router.provider_names
        }
        return _dump_provider_credentials(normalized), normalized
    if router.provider_keys_kms_key_name is None:
        raise ValueError("Stored router provider credentials have no KMS key name.")
    plaintext = await cipher.decrypt(
        router.provider_keys_ciphertext,
        key_name=router.provider_keys_kms_key_name,
    )
    try:
        decoded = json.loads(plaintext)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "Stored router provider credentials are invalid JSON."
        ) from exc
    if not isinstance(decoded, dict):
        raise ValueError("Stored router provider credentials must be an object.")
    return decoded, _normalize_stored_provider_credentials(decoded)


def _credentials_from_bindings(
    bindings: dict[str, ModelRouterProviderCredentialBinding],
) -> dict[str, _StoredProviderCredential]:
    credentials: dict[str, _StoredProviderCredential] = {}
    for provider, binding in bindings.items():
        if binding.source == "managed":
            credentials[provider] = _StoredProviderCredential(source="managed")
        elif binding.source == "credential" and binding.credential_id is not None:
            credentials[provider] = _StoredProviderCredential(
                source="user",
                credential_id=binding.credential_id,
            )
        else:
            raise ValueError(
                f"Stored binding for {provider_label(provider)} is invalid."
            )
    return credentials


async def _router_plans(
    session: AsyncSession,
    *,
    cipher: CredentialCipher,
    routers: list[ModelRouter],
    credentials_by_id: dict[str, OrganizationCredential],
    referenced_providers: dict[str, set[str]],
    errors: list[ProviderCredentialMigrationError],
) -> tuple[list[_RouterPlan], dict[str, _MigratedCredentialPlan]]:
    existing_migrated = {
        record.migration_key: record
        for record in credentials_by_id.values()
        if record.migration_key is not None
    }
    migrated_plans: dict[str, _MigratedCredentialPlan] = {}
    plans: list[_RouterPlan] = []
    existing_binding_rows = list(
        await session.scalars(
            select(ModelRouterProviderCredentialBinding).order_by(
                ModelRouterProviderCredentialBinding.router_id,
                ModelRouterProviderCredentialBinding.provider,
            )
        )
    )
    bindings_by_router: dict[str, dict[str, ModelRouterProviderCredentialBinding]] = {}
    for binding in existing_binding_rows:
        bindings_by_router.setdefault(binding.router_id, {})[binding.provider] = binding

    for router in routers:
        try:
            decoded, stored_credentials = await _legacy_router_credentials(
                cipher=cipher,
                router=router,
            )
            existing_bindings = bindings_by_router.get(router.id, {})
            if existing_bindings:
                stored_credentials = _credentials_from_bindings(existing_bindings)
            before_fingerprints: dict[str, str] = {}
            binding_plans: list[_BindingPlan] = []
            serialized_credentials: dict[str, _StoredProviderCredential] = {}
            for provider, stored in sorted(stored_credentials.items()):
                resolved = await _resolved_credential(
                    cipher=cipher,
                    provider=provider,
                    stored=stored,
                    credentials_by_id=credentials_by_id,
                    organization_id=router.organization_id,
                )
                before_fingerprints[provider] = _fingerprint(provider, resolved)
                if stored.source == "managed":
                    binding_plans.append(
                        _BindingPlan(
                            provider=provider,
                            source="managed",
                            legacy_credential=stored,
                        )
                    )
                    serialized_credentials[provider] = stored
                    continue
                if stored.credential_id is not None:
                    referenced_providers.setdefault(stored.credential_id, set()).add(
                        provider
                    )
                    legacy_credential = (
                        _StoredProviderCredential(
                            source="user",
                            aws_sigv4=resolved.aws_sigv4,
                        )
                        if resolved.aws_sigv4 is not None
                        else _StoredProviderCredential(
                            source="user",
                            credential_id=stored.credential_id,
                        )
                    )
                    binding_plans.append(
                        _BindingPlan(
                            provider=provider,
                            source="credential",
                            credential_id=stored.credential_id,
                            legacy_credential=legacy_credential,
                        )
                    )
                    serialized_credentials[provider] = legacy_credential
                    continue

                migration_key = f"router:{router.id}:provider:{provider}"
                if stored.aws_sigv4 is not None:
                    credential_plaintext = _serialize_aws_sigv4_credential_payload(
                        stored.aws_sigv4
                    )
                    auth_scheme = "aws_sigv4"
                    safe_metadata = {"region": stored.aws_sigv4.region}
                elif stored.key is not None:
                    credential_plaintext = stored.key
                    auth_scheme = "api_key"
                    safe_metadata = {}
                else:
                    raise ValueError(
                        f"Provider credential for {provider_label(provider)} is missing."
                    )
                migrated = migrated_plans.get(migration_key)
                if migrated is None:
                    migrated = _MigratedCredentialPlan(
                        migration_key=migration_key,
                        organization_id=router.organization_id,
                        router_id=router.id,
                        provider=provider,
                        name=_migrated_router_credential_name(router.id, provider),
                        label=f"{router.name} · {provider_label(provider)}",
                        auth_scheme=auth_scheme,
                        safe_metadata=safe_metadata,
                        created_by_user_id=router.created_by_user_id,
                        plaintext=credential_plaintext,
                        record=existing_migrated.get(migration_key),
                    )
                    migrated_plans[migration_key] = migrated
                if migrated.record is not None:
                    if (
                        migrated.record.organization_id != router.organization_id
                        or migrated.record.provider not in {None, provider}
                    ):
                        raise ValueError(
                            "Existing migrated credential has incompatible ownership or provider metadata."
                        )
                    credential_id = migrated.record.id
                else:
                    credential_id = None
                legacy_credential = (
                    _StoredProviderCredential(
                        source="user",
                        aws_sigv4=stored.aws_sigv4,
                    )
                    if stored.aws_sigv4 is not None
                    else _StoredProviderCredential(
                        source="user",
                        credential_id=credential_id or migration_key,
                    )
                )
                binding_plans.append(
                    _BindingPlan(
                        provider=provider,
                        source="credential",
                        credential_id=credential_id,
                        migrated_credential=migrated,
                        legacy_credential=legacy_credential,
                    )
                )
                serialized_credentials[provider] = legacy_credential

            bindings_need_write = len(existing_bindings) != len(binding_plans)
            if not bindings_need_write:
                for binding in binding_plans:
                    existing = existing_bindings.get(binding.provider)
                    if (
                        existing is None
                        or existing.source != binding.source
                        or existing.credential_id != binding.credential_id
                    ):
                        bindings_need_write = True
                        break
            expected_legacy = _dump_provider_credentials(serialized_credentials)
            legacy_needs_write = decoded != expected_legacy
            plans.append(
                _RouterPlan(
                    record=router,
                    bindings=tuple(binding_plans),
                    before_fingerprints=before_fingerprints,
                    bindings_need_write=bindings_need_write,
                    legacy_needs_write=legacy_needs_write,
                )
            )
        except (TypeError, ValueError) as exc:
            errors.append(
                ProviderCredentialMigrationError(
                    resource_type="router",
                    resource_id=router.id,
                    message=str(exc),
                )
            )
    return plans, migrated_plans


def _credential_metadata_plans(
    credentials: list[OrganizationCredential],
    *,
    referenced_providers: dict[str, set[str]],
    custom_model_credential_ids: set[str],
) -> list[_CredentialMetadataPlan]:
    plans: list[_CredentialMetadataPlan] = []
    for record in credentials:
        providers = referenced_providers.get(record.id, set())
        if len(providers) == 1:
            inferred_provider = next(iter(providers))
        elif providers:
            inferred_provider = None
        else:
            inferred_provider = _oauth_provider(
                record
            ) or _provider_from_credential_name(record.name)
        provider = record.provider or inferred_provider
        auth_scheme = record.auth_scheme or (
            "oauth" if record.credential_kind == "oauth" else "api_key"
        )
        label = record.label or record.name
        safe_metadata = {
            str(key): str(value) for key, value in (record.safe_metadata or {}).items()
        }
        if (
            record.provider != provider
            or record.auth_scheme != auth_scheme
            or record.label != label
            or record.safe_metadata != safe_metadata
            or record.payload_version != 1
        ):
            plans.append(
                _CredentialMetadataPlan(
                    record=record,
                    provider=provider,
                    auth_scheme=auth_scheme,
                    label=label,
                    safe_metadata=safe_metadata,
                    custom_model_reference=record.id in custom_model_credential_ids,
                )
            )
    return plans


async def _verify_router(
    session: AsyncSession,
    *,
    cipher: CredentialCipher,
    plan: _RouterPlan,
) -> bool:
    rows = (
        await session.execute(
            select(
                ModelRouterProviderCredentialBinding,
                OrganizationCredential,
            )
            .outerjoin(
                OrganizationCredential,
                OrganizationCredential.id
                == ModelRouterProviderCredentialBinding.credential_id,
            )
            .where(ModelRouterProviderCredentialBinding.router_id == plan.record.id)
        )
    ).all()
    after: dict[str, str] = {}
    for binding, credential in rows:
        if binding.source == "managed":
            stored = _StoredProviderCredential(source="managed")
        elif credential is None:
            return False
        else:
            stored = await _resolved_credential(
                cipher=cipher,
                provider=binding.provider,
                stored=_StoredProviderCredential(
                    source="user",
                    credential_id=credential.id,
                ),
                credentials_by_id={credential.id: credential},
                organization_id=plan.record.organization_id,
            )
        after[binding.provider] = _fingerprint(binding.provider, stored)
    return after == plan.before_fingerprints


async def migrate_provider_credentials(
    session: AsyncSession,
    *,
    cipher: CredentialCipher,
    apply: bool = False,
) -> ProviderCredentialMigrationReport:
    """Preview or atomically apply the provider credential migration."""
    credential_query = select(OrganizationCredential).order_by(
        OrganizationCredential.id
    )
    router_query = (
        select(ModelRouter)
        .where(ModelRouter.deleted_at.is_(None))
        .order_by(ModelRouter.id)
    )
    custom_model_query = select(RoutingModelCatalogEntry).where(
        RoutingModelCatalogEntry.organization_id.is_not(None),
        RoutingModelCatalogEntry.credential_id.is_not(None),
    )
    if apply:
        credential_query = credential_query.with_for_update()
        router_query = router_query.with_for_update()
        custom_model_query = custom_model_query.with_for_update()
    credentials = list(await session.scalars(credential_query))
    credentials_by_id = {record.id: record for record in credentials}
    routers = list(await session.scalars(router_query))
    custom_models = list(await session.scalars(custom_model_query))
    referenced_providers: dict[str, set[str]] = {}
    custom_model_credential_ids: set[str] = set()
    errors: list[ProviderCredentialMigrationError] = []
    for model in custom_models:
        credential_id = model.credential_id
        if credential_id is None:
            errors.append(
                ProviderCredentialMigrationError(
                    resource_type="custom_model",
                    resource_id=model.catalog_entry_id,
                    message="Referenced organization credential is unavailable.",
                )
            )
            continue
        credential = credentials_by_id.get(credential_id)
        if (
            credential is None
            or credential.organization_id != model.organization_id
            or credential.scope != "organization"
            or credential.deleted_at is not None
        ):
            errors.append(
                ProviderCredentialMigrationError(
                    resource_type="custom_model",
                    resource_id=model.catalog_entry_id,
                    message="Referenced organization credential is unavailable.",
                )
            )
            continue
        if credential.provider is not None and credential.provider != model.provider:
            errors.append(
                ProviderCredentialMigrationError(
                    resource_type="custom_model",
                    resource_id=model.catalog_entry_id,
                    message="Referenced credential has incompatible provider metadata.",
                )
            )
            continue
        if credential.auth_scheme == "aws_sigv4" and model.provider != "amazon-bedrock":
            errors.append(
                ProviderCredentialMigrationError(
                    resource_type="custom_model",
                    resource_id=model.catalog_entry_id,
                    message="Referenced credential has incompatible authentication metadata.",
                )
            )
            continue
        referenced_providers.setdefault(credential_id, set()).add(model.provider)
        custom_model_credential_ids.add(credential_id)

    router_plans, migrated_plans = await _router_plans(
        session,
        cipher=cipher,
        routers=routers,
        credentials_by_id=credentials_by_id,
        referenced_providers=referenced_providers,
        errors=errors,
    )
    metadata_plans = _credential_metadata_plans(
        credentials,
        referenced_providers=referenced_providers,
        custom_model_credential_ids=custom_model_credential_ids,
    )
    generic_preserved = sum(
        plan.provider is None and plan.record.credential_kind == "secret"
        for plan in metadata_plans
    )
    routers_migrated = sum(
        plan.bindings_need_write or plan.legacy_needs_write for plan in router_plans
    )
    bindings_written = sum(
        len(plan.bindings) for plan in router_plans if plan.bindings_need_write
    )
    credentials_created = sum(plan.record is None for plan in migrated_plans.values())
    credentials_updated = 0
    for plan in migrated_plans.values():
        if plan.record is None:
            continue
        plaintext = await cipher.decrypt(
            plan.record.ciphertext,
            key_name=plan.record.kms_key_name,
        )
        plan.needs_update = (
            plaintext != plan.plaintext
            or plan.record.label != plan.label
            or plan.record.provider != plan.provider
            or plan.record.auth_scheme != plan.auth_scheme
            or plan.record.safe_metadata != plan.safe_metadata
            or plan.record.payload_version != 1
            or plan.record.credential_kind != "secret"
            or plan.record.oauth_provider is not None
            or plan.record.kms_key_name != cipher.key_name
            or plan.record.value_fingerprint
            != hashlib.sha256(plan.plaintext.encode("utf-8")).hexdigest()
            or plan.record.deleted_at is not None
        )
        if plan.needs_update:
            credentials_updated += 1

    def report(*, applied: bool, verified: int) -> ProviderCredentialMigrationReport:
        return ProviderCredentialMigrationReport(
            dry_run=not apply,
            applied=applied,
            credentials_scanned=len(credentials),
            credentials_typed=len(metadata_plans),
            generic_credentials_preserved=generic_preserved,
            custom_model_credentials_typed=sum(
                plan.custom_model_reference for plan in metadata_plans
            ),
            routers_scanned=len(routers),
            routers_migrated=routers_migrated,
            routers_already_migrated=len(router_plans) - routers_migrated,
            bindings_written=bindings_written,
            credentials_created=credentials_created,
            credentials_updated=credentials_updated,
            routers_verified=verified,
            errors=tuple(errors),
        )

    if not apply or errors:
        return report(applied=False, verified=0)

    now = datetime.now(tz=UTC)
    for plan in metadata_plans:
        plan.record.provider = plan.provider
        plan.record.auth_scheme = plan.auth_scheme
        plan.record.label = plan.label
        plan.record.safe_metadata = plan.safe_metadata
        plan.record.payload_version = 1

    for plan in migrated_plans.values():
        if plan.record is None:
            name_conflict = await session.scalar(
                select(OrganizationCredential).where(
                    OrganizationCredential.organization_id == plan.organization_id,
                    OrganizationCredential.name == plan.name,
                )
            )
            if name_conflict is not None:
                errors.append(
                    ProviderCredentialMigrationError(
                        resource_type="router",
                        resource_id=plan.router_id,
                        message="Generated credential name conflicts with an existing credential.",
                    )
                )
                await session.rollback()
                return report(applied=False, verified=0)
            ciphertext = await cipher.encrypt(plan.plaintext)
            fingerprint = hashlib.sha256(plan.plaintext.encode("utf-8")).hexdigest()
            plan.record = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=plan.organization_id,
                owner_user_id=None,
                scope="organization",
                name=plan.name,
                label=plan.label,
                provider=plan.provider,
                auth_scheme=plan.auth_scheme,
                safe_metadata=plan.safe_metadata,
                payload_version=1,
                migration_key=plan.migration_key,
                credential_kind="secret",
                oauth_provider=None,
                ciphertext=ciphertext,
                kms_key_name=cipher.key_name,
                value_fingerprint=fingerprint,
                created_by_user_id=plan.created_by_user_id,
                updated_by_user_id=plan.created_by_user_id,
                created_at=now,
                updated_at=now,
                last_used_at=None,
                deleted_at=None,
            )
            session.add(plan.record)
        elif plan.needs_update:
            plan.record.ciphertext = await cipher.encrypt(plan.plaintext)
            plan.record.label = plan.label
            plan.record.provider = plan.provider
            plan.record.auth_scheme = plan.auth_scheme
            plan.record.safe_metadata = plan.safe_metadata
            plan.record.payload_version = 1
            plan.record.credential_kind = "secret"
            plan.record.oauth_provider = None
            plan.record.kms_key_name = cipher.key_name
            plan.record.value_fingerprint = hashlib.sha256(
                plan.plaintext.encode("utf-8")
            ).hexdigest()
            plan.record.updated_by_user_id = plan.created_by_user_id
            plan.record.updated_at = now
            plan.record.deleted_at = None
    await session.flush()

    for plan in router_plans:
        serialized: dict[str, _StoredProviderCredential] = {}
        if plan.bindings_need_write:
            await session.execute(
                delete(ModelRouterProviderCredentialBinding).where(
                    ModelRouterProviderCredentialBinding.router_id == plan.record.id
                )
            )
        for binding in plan.bindings:
            credential_id = binding.credential_id
            if binding.migrated_credential is not None:
                migrated_record = binding.migrated_credential.record
                if migrated_record is None:
                    raise RuntimeError(
                        "Migrated provider credential was not persisted before binding."
                    )
                credential_id = migrated_record.id
            if plan.bindings_need_write:
                session.add(
                    ModelRouterProviderCredentialBinding(
                        router_id=plan.record.id,
                        provider=binding.provider,
                        source=binding.source,
                        credential_id=credential_id,
                        created_at=now,
                        updated_at=now,
                    )
                )
            if (
                binding.legacy_credential is not None
                and binding.legacy_credential.aws_sigv4 is not None
            ):
                serialized[binding.provider] = binding.legacy_credential
            else:
                serialized[binding.provider] = _StoredProviderCredential(
                    source="managed" if binding.source == "managed" else "user",
                    credential_id=credential_id,
                )
        if plan.legacy_needs_write:
            plan.record.provider_keys_ciphertext = await cipher.encrypt(
                json.dumps(_dump_provider_credentials(serialized))
            )
            plan.record.provider_keys_kms_key_name = cipher.key_name
    await session.flush()

    verified = 0
    for plan in router_plans:
        if await _verify_router(session, cipher=cipher, plan=plan):
            verified += 1
            continue
        errors.append(
            ProviderCredentialMigrationError(
                resource_type="router",
                resource_id=plan.record.id,
                message="Resolved provider authentication changed during migration.",
            )
        )
    if errors:
        await session.rollback()
        return report(applied=False, verified=verified)
    await session.commit()
    return report(applied=True, verified=verified)


def _build_cipher() -> InsecureTestCredentialCipher | GoogleKmsCredentialCipher:
    backend = os.environ.get("CREDENTIALS_CIPHER_BACKEND", "kms").strip().lower()
    if backend == "insecure":
        return InsecureTestCredentialCipher()
    if backend != "kms":
        raise RuntimeError("CREDENTIALS_CIPHER_BACKEND must be 'kms' or 'insecure'.")
    key_name = os.environ.get("CREDENTIALS_KMS_KEY_NAME", "").strip()
    if not key_name:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    return GoogleKmsCredentialCipher(
        key_name,
        client=kms.KeyManagementServiceClient(),
    )


async def _run(*, apply: bool) -> int:
    engine = build_async_engine()
    try:
        session_factory = build_async_session_factory(engine)
        async with session_factory() as session:
            report = await migrate_provider_credentials(
                session,
                cipher=_build_cipher(),
                apply=apply,
            )
    finally:
        await engine.dispose()
    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 1 if report.errors or (apply and not report.applied) else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the atomic migration. Without this flag the command is read-only.",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(apply=args.apply)))


if __name__ == "__main__":
    main()
