"""Router provider credential normalization and runtime adaptation."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
import hashlib
import json
import re
from typing import Literal

from agent_host.contracts import (
    ResolvedOrganizationCredential,
    SubscriptionOAuthProvider,
)

from .routing_model_catalog import (
    RouterModelExecutionConfig,
    normalize_provider_name,
    provider_label,
)
from .routing_model_catalog.providers import endpoint_from_credential

ProviderKeySource = Literal["user", "managed"]
ResolvedProviderKeySource = Literal["user", "managed", "subscription"]


@dataclass(frozen=True, slots=True)
class _AwsSigV4ProviderAuth:
    access_key_id: str
    secret_access_key: str
    session_token: str | None
    region: str


@dataclass(frozen=True, slots=True)
class _AwsAssumeRoleProviderAuth:
    role_arn: str
    external_id: str
    region: str


@dataclass(frozen=True, slots=True)
class _AzureApiKeyProviderAuth:
    api_key: str
    endpoint: str


AWS_AUTH_SCHEMES = frozenset({"aws_sigv4", "aws_assume_role"})
AZURE_API_KEY_SCHEME = "azure_api_key"


# Where ChatGPT subscriptions execute Codex requests and read usage.
CHATGPT_BACKEND_URL = "https://chatgpt.com/backend-api"


@dataclass(frozen=True, slots=True)
class StoredProviderCredential:
    source: ResolvedProviderKeySource
    key: str | None = None
    credential_id: str | None = None
    aws_sigv4: _AwsSigV4ProviderAuth | None = None
    aws_assume_role: _AwsAssumeRoleProviderAuth | None = None
    # Microsoft Azure keys ride in `key`; the resource origin that keys the
    # per-model base URL is kept alongside it.
    azure_endpoint: str | None = None
    oauth_provider: SubscriptionOAuthProvider | None = None
    # The user's subscription credential row serving this provider. Kept apart
    # from `credential_id`, which names an organization secret to resolve.
    subscription_credential_id: str | None = None

    @property
    def aws_auth(self) -> _AwsSigV4ProviderAuth | _AwsAssumeRoleProviderAuth | None:
        """Structured AWS authentication that signs Bedrock requests, if any."""
        return self.aws_sigv4 if self.aws_sigv4 is not None else self.aws_assume_role


def merge_provider_auth_updates(
    provider_auth: dict[str, object] | None,
    *,
    current: dict[str, StoredProviderCredential],
) -> dict[str, object] | None:
    if provider_auth is None:
        return None
    merged: dict[str, object] = {}
    for provider, value in provider_auth.items():
        if not isinstance(value, dict):
            merged[provider] = value
            continue
        access_key_id = value.get("access_key_id")
        secret_access_key = value.get("secret_access_key")
        session_token = value.get("session_token")
        secrets_omitted = (
            access_key_id is None
            and secret_access_key is None
            and session_token is None
        )
        secrets_blank = (
            isinstance(access_key_id, str)
            and not access_key_id.strip()
            and isinstance(secret_access_key, str)
            and not secret_access_key.strip()
            and session_token is None
        )
        if not secrets_omitted and not secrets_blank:
            merged[provider] = value
            continue
        name = normalize_provider_name(provider)
        existing = current.get(name)
        existing_auth = existing.aws_sigv4 if existing is not None else None
        if existing_auth is None:
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires existing AWS credentials for a region-only update."
            )
        merged[provider] = {
            **value,
            "access_key_id": existing_auth.access_key_id,
            "secret_access_key": existing_auth.secret_access_key,
            "session_token": existing_auth.session_token,
        }
    return merged


def normalize_provider_auth_updates(
    provider_auth: dict[str, object] | None,
) -> dict[str, StoredProviderCredential]:
    if provider_auth is None:
        return {}
    normalized: dict[str, StoredProviderCredential] = {}
    for provider, value in provider_auth.items():
        name = normalize_provider_name(provider)
        if name != "amazon-bedrock":
            raise ValueError(
                f"Structured provider authentication is not supported for {provider_label(name)}."
            )
        if not isinstance(value, dict):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} must be an object."
            )
        auth_type = value.get("type")
        if not isinstance(auth_type, str) or auth_type != "aws_sigv4":
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an unsupported type."
            )
        access_key_id = value.get("access_key_id")
        secret_access_key = value.get("secret_access_key")
        session_token = value.get("session_token")
        region = value.get("region")
        if not isinstance(access_key_id, str) or not access_key_id.strip():
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires an access key id."
            )
        if not isinstance(secret_access_key, str) or not secret_access_key.strip():
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires a secret access key."
            )
        if session_token is not None and not (
            isinstance(session_token, str) and session_token.strip()
        ):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an invalid session token."
            )
        if not isinstance(region, str) or not _AWS_REGION_PATTERN.match(region.strip()):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an invalid AWS region."
            )
        normalized[name] = StoredProviderCredential(
            source="user",
            aws_sigv4=_AwsSigV4ProviderAuth(
                access_key_id=access_key_id.strip(),
                secret_access_key=secret_access_key.strip(),
                session_token=(
                    session_token.strip() if isinstance(session_token, str) else None
                ),
                region=region.strip(),
            ),
        )
    return normalized


_AWS_REGION_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$")
_AWS_ROLE_ARN_PATTERN = re.compile(
    r"^arn:aws(?:-[a-z]+)?:iam::[0-9]{12}:role/[\w+=,.@/-]+$"
)
_AZURE_ENDPOINT_PATTERN = re.compile(
    r"^https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$"
)


def normalize_azure_api_key_auth(value: object) -> _AzureApiKeyProviderAuth:
    """Validate one decoded ``azure_api_key`` credential payload."""
    if not isinstance(value, dict) or value.get("type") != AZURE_API_KEY_SCHEME:
        raise ValueError("Microsoft Azure credential payload is invalid.")
    api_key = value.get("api_key")
    endpoint = value.get("endpoint")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("Microsoft Azure credential API key is invalid.")
    if not isinstance(endpoint, str) or not _AZURE_ENDPOINT_PATTERN.match(
        endpoint.strip().rstrip("/")
    ):
        raise ValueError(
            "Microsoft Azure credential endpoint must be the resource origin, "
            "for example https://my-resource.services.ai.azure.com."
        )
    return _AzureApiKeyProviderAuth(
        api_key=api_key.strip(),
        endpoint=endpoint.strip().rstrip("/"),
    )


def azure_model_base_url(endpoint: str, api: str) -> str:
    """Per-model base URL on one Azure resource: Claude under /anthropic, else /openai/v1."""
    if api == "anthropic-messages":
        return f"{endpoint}/anthropic"
    return f"{endpoint}/openai/v1"


def normalize_aws_assume_role_auth(value: object) -> _AwsAssumeRoleProviderAuth:
    """Validate one decoded ``aws_assume_role`` credential payload."""
    if not isinstance(value, dict) or value.get("type") != "aws_assume_role":
        raise ValueError("AWS AssumeRole credential payload is invalid.")
    role_arn = value.get("role_arn")
    external_id = value.get("external_id")
    region = value.get("region")
    if not isinstance(role_arn, str) or not _AWS_ROLE_ARN_PATTERN.match(
        role_arn.strip()
    ):
        raise ValueError("AWS AssumeRole credential role ARN is invalid.")
    if not isinstance(external_id, str) or not external_id.strip():
        raise ValueError("AWS AssumeRole credential external ID is invalid.")
    if not isinstance(region, str) or not _AWS_REGION_PATTERN.match(region.strip()):
        raise ValueError("AWS AssumeRole credential region is invalid.")
    return _AwsAssumeRoleProviderAuth(
        role_arn=role_arn.strip(),
        external_id=external_id.strip(),
        region=region.strip(),
    )


def provider_key_sources(
    credentials: dict[str, StoredProviderCredential],
) -> dict[str, ResolvedProviderKeySource]:
    return {provider: credentials[provider].source for provider in sorted(credentials)}


def provider_credential_ids(
    credentials: dict[str, StoredProviderCredential],
) -> dict[str, str]:
    return {
        provider: credential.credential_id
        for provider, credential in sorted(credentials.items())
        if credential.credential_id is not None
    }


def subscription_credential_ids(
    credentials: dict[str, StoredProviderCredential],
) -> dict[str, str]:
    return {
        provider: credential.subscription_credential_id
        for provider, credential in sorted(credentials.items())
        if credential.subscription_credential_id is not None
    }


def provider_auth_summaries(
    credentials: dict[str, StoredProviderCredential],
) -> dict[str, dict[str, str]]:
    summaries: dict[str, dict[str, str]] = {}
    for provider, credential in sorted(credentials.items()):
        if credential.aws_sigv4 is not None:
            summaries[provider] = {
                "type": "aws_sigv4",
                "region": credential.aws_sigv4.region,
            }
        elif credential.aws_assume_role is not None:
            summaries[provider] = {
                "type": "aws_assume_role",
                "region": credential.aws_assume_role.region,
                "role_arn": credential.aws_assume_role.role_arn,
            }
    return summaries


def credentials_for_providers(
    credentials: dict[str, StoredProviderCredential], providers: Iterable[str]
) -> dict[str, StoredProviderCredential]:
    required_providers = set(providers)
    missing = required_providers - set(credentials)
    if missing:
        provider = sorted(missing)[0]
        raise ValueError(
            f"Stored router provider credentials for {provider_label(provider)} are missing."
        )
    return {provider: credentials[provider] for provider in sorted(required_providers)}


def provider_managed_key_support(
    model_configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, bool]:
    support: dict[str, bool] = {}
    for config in model_configs.values():
        support[config.provider] = support.get(config.provider, True) and bool(
            config.supports_managed_key
        )
    return support


def custom_provider_credential_ids(
    model_configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, str]:
    credentials: dict[str, str] = {}
    for config in model_configs.values():
        if config.credential_id is None:
            continue
        existing = credentials.get(config.provider)
        if existing is not None and existing != config.credential_id:
            raise ValueError(
                f"Custom provider {provider_label(config.provider)} has multiple credentials."
            )
        credentials[config.provider] = config.credential_id
    return credentials


def validate_managed_key_sources_supported(
    credentials: dict[str, StoredProviderCredential],
    model_configs: dict[str, RouterModelExecutionConfig],
) -> None:
    support = provider_managed_key_support(model_configs)
    for provider, credential in credentials.items():
        if credential.source == "managed" and not support.get(provider, False):
            raise ValueError(
                f"Dari-managed {provider_label(provider)} provider keys are not available for one or more enabled models."
            )


def selected_provider_key_source(
    *,
    key_update: str | None,
    credential_update: StoredProviderCredential | None,
    source_update: ProviderKeySource | None,
    current: StoredProviderCredential | None,
) -> ProviderKeySource:
    if source_update is not None:
        return source_update
    if (
        key_update is not None
        or credential_update is not None
        or (current is not None and current.aws_auth is not None)
    ):
        return "user"
    if current is not None:
        return current.source
    return "user"


def serialize_aws_sigv4_credential_payload(
    auth: _AwsSigV4ProviderAuth,
) -> str:
    return json.dumps(
        {
            "type": "aws_sigv4",
            "access_key_id": auth.access_key_id,
            "secret_access_key": auth.secret_access_key,
            **(
                {"session_token": auth.session_token}
                if auth.session_token is not None
                else {}
            ),
            "region": auth.region,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def parse_aws_sigv4_credential_payload(
    plaintext: str,
) -> _AwsSigV4ProviderAuth:
    try:
        decoded = json.loads(plaintext)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored AWS credential payload is invalid.") from exc
    normalized = normalize_provider_auth_updates({"amazon-bedrock": decoded})
    credential = normalized["amazon-bedrock"]
    if credential.aws_sigv4 is None:
        raise ValueError("Stored AWS credential payload is invalid.")
    return credential.aws_sigv4


def serialize_aws_assume_role_credential_payload(
    auth: _AwsAssumeRoleProviderAuth,
) -> str:
    return json.dumps(
        {
            "type": "aws_assume_role",
            "role_arn": auth.role_arn,
            "external_id": auth.external_id,
            "region": auth.region,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def parse_aws_assume_role_credential_payload(
    plaintext: str,
) -> _AwsAssumeRoleProviderAuth:
    try:
        decoded = json.loads(plaintext)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored AWS credential payload is invalid.") from exc
    return normalize_aws_assume_role_auth(decoded)


def parse_azure_api_key_credential_payload(
    plaintext: str,
) -> _AzureApiKeyProviderAuth:
    try:
        decoded = json.loads(plaintext)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "Stored Microsoft Azure credential payload is invalid."
        ) from exc
    return normalize_azure_api_key_auth(decoded)


def azure_stored_provider_credential(
    plaintext: str,
    *,
    credential_id: str,
) -> StoredProviderCredential:
    auth = parse_azure_api_key_credential_payload(plaintext)
    return StoredProviderCredential(
        source="user",
        key=auth.api_key,
        credential_id=credential_id,
        azure_endpoint=auth.endpoint,
    )


def resolved_organization_provider_credential(
    stored: ResolvedOrganizationCredential,
    *,
    credential_id: str,
) -> StoredProviderCredential:
    value = stored.value.strip()
    if not value:
        raise ValueError(f"Credential {stored.name} is empty.")
    if stored.auth_scheme == "aws_sigv4":
        return StoredProviderCredential(
            source="user",
            credential_id=credential_id,
            aws_sigv4=parse_aws_sigv4_credential_payload(value),
        )
    if stored.auth_scheme == "aws_assume_role":
        return StoredProviderCredential(
            source="user",
            credential_id=credential_id,
            aws_assume_role=parse_aws_assume_role_credential_payload(value),
        )
    if stored.auth_scheme == AZURE_API_KEY_SCHEME:
        return azure_stored_provider_credential(value, credential_id=credential_id)
    return StoredProviderCredential(
        source="user",
        key=value,
        credential_id=credential_id,
        oauth_provider=stored.oauth_provider,
    )


def inline_router_credential_name(router_id: str, provider: str) -> str:
    suffix = hashlib.sha256(f"{router_id}:{provider}".encode()).hexdigest()[:12]
    normalized_provider = re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_")
    return f"ROUTER_{normalized_provider}_{suffix.upper()}"


def validate_organization_credential_provider(
    provider: str,
    *,
    credential_name: str,
    credential_kind: str,
    credential_provider: str | None = None,
    auth_scheme: str | None = None,
    allow_custom_bedrock: bool = False,
) -> None:
    compatible_custom_bedrock_credential = (
        allow_custom_bedrock
        and credential_provider == "amazon-bedrock"
        and auth_scheme in AWS_AUTH_SCHEMES
    )
    if credential_kind != "secret":
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )
    if (
        credential_provider is not None
        and credential_provider != provider
        and not compatible_custom_bedrock_credential
    ):
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )
    if (
        auth_scheme in AWS_AUTH_SCHEMES
        and provider != "amazon-bedrock"
        and not compatible_custom_bedrock_credential
    ):
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )
    if (auth_scheme == AZURE_API_KEY_SCHEME) != endpoint_from_credential(provider):
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )


def model_configs_for_credentials(
    model_configs: dict[str, RouterModelExecutionConfig],
    credentials: dict[str, StoredProviderCredential],
    *,
    codex_backend_url: str = CHATGPT_BACKEND_URL,
) -> dict[str, RouterModelExecutionConfig]:
    oauth_providers = {
        provider: credential.oauth_provider
        for provider, credential in credentials.items()
        if credential.oauth_provider is not None
    }
    aws_providers = {
        provider
        for provider, credential in credentials.items()
        if credential.aws_auth is not None
    }
    azure_endpoints = {
        provider: credential.azure_endpoint
        for provider, credential in credentials.items()
        if credential.azure_endpoint is not None
    }
    if not oauth_providers and not aws_providers and not azure_endpoints:
        return model_configs
    return {
        model_id: _model_config_for_credential(
            config,
            oauth_providers=oauth_providers,
            aws_providers=aws_providers,
            azure_endpoints=azure_endpoints,
            codex_backend_url=codex_backend_url,
        )
        for model_id, config in model_configs.items()
    }


def _model_config_for_credential(
    config: RouterModelExecutionConfig,
    *,
    oauth_providers: dict[str, SubscriptionOAuthProvider],
    aws_providers: set[str],
    azure_endpoints: dict[str, str],
    codex_backend_url: str,
) -> RouterModelExecutionConfig:
    if config.provider in aws_providers:
        return replace(config, api="bedrock-converse-stream")
    endpoint = azure_endpoints.get(config.provider)
    if endpoint is not None:
        return replace(config, base_url=azure_model_base_url(endpoint, config.api))
    return model_config_for_oauth(config, oauth_providers, codex_backend_url)


def with_subscription_provider_aliases[T](
    mapping: dict[str, T],
    credentials: dict[str, StoredProviderCredential],
) -> dict[str, T]:
    """Mirror credential entries under the subscription serving provider.

    model_config_for_oauth rewrites a config's provider (openai ->
    openai-codex) when the stored credential is a personal subscription, and
    the runtime looks provider keys up by that serving provider, so the
    resolution response must carry the credential under both names.
    """
    aliased = dict(mapping)
    for provider, credential in credentials.items():
        if (
            provider == "openai"
            and credential.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
            and provider in aliased
        ):
            aliased["openai-codex"] = aliased[provider]
    return aliased


def model_config_for_oauth(
    config: RouterModelExecutionConfig,
    oauth_providers: dict[str, SubscriptionOAuthProvider],
    codex_backend_url: str,
) -> RouterModelExecutionConfig:
    oauth_provider = oauth_providers.get(config.provider)
    if (
        config.provider == "openai"
        and oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
    ):
        return replace(
            config,
            provider="openai-codex",
            api="openai-codex-responses",
            base_url=codex_backend_url,
            supports_fast_mode=False,
            fast_mode_cost=None,
        )
    if (
        config.provider == "anthropic"
        and oauth_provider == SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    ):
        return replace(
            config,
            supports_fast_mode=False,
            fast_mode_cost=None,
        )
    return config
