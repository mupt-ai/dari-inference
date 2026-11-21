"""Provider identity, labels, and built-in execution defaults.

Built-in execution providers are either model providers, defined here, or
gateways (``gateways.py``); both share one slug namespace. Unknown slugs are
organization custom providers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from collections.abc import Mapping

from .gateways import GATEWAYS, Gateway


@dataclass(frozen=True, slots=True)
class ProviderDefaults:
    label: str
    base_url: str | None
    api: str
    # The saved credential carries the customer's resource endpoint, so
    # built-in mappings for this provider declare no base_url of their own.
    endpoint_from_credential: bool = False


_PROVIDER_DEFAULTS: Mapping[str, ProviderDefaults] = MappingProxyType(
    {
        "openai": ProviderDefaults(
            label="OpenAI",
            base_url="https://api.openai.com/v1",
            api="openai-responses",
        ),
        "anthropic": ProviderDefaults(
            label="Anthropic",
            base_url="https://api.anthropic.com",
            api="anthropic-messages",
        ),
        "fireworks": ProviderDefaults(
            label="Fireworks",
            base_url="https://api.fireworks.ai/inference/v1",
            api="openai-completions",
        ),
        "meta": ProviderDefaults(label="Meta", base_url=None, api="openai-responses"),
        "xai": ProviderDefaults(
            label="xAI",
            base_url="https://api.x.ai/v1",
            api="openai-responses",
        ),
        # A flat-rate plan for open models, BYOK only. Mappings name each
        # model's own API path under https://opencode.ai/inference/go/.
        "opencode-go": ProviderDefaults(
            label="OpenCode Go",
            base_url="https://opencode.ai/inference/go/openai/v1",
            api="openai-completions",
        ),
        # Flat plans served only by personal subscriptions. Copilot accounts
        # each have their own API origin, named in the access token, so the
        # gateway sends to that origin; this one is the individual plans'.
        "github-copilot": ProviderDefaults(
            label="GitHub Copilot",
            base_url="https://api.individual.githubcopilot.com",
            api="openai-responses",
        ),
        # A Token Pass key on Vercel AI Gateway, which serves only the
        # gateway's featured models and never bills overage.
        "vercel-token-pass": ProviderDefaults(
            label="Vercel Token Pass",
            base_url="https://ai-gateway.vercel.sh",
            api="anthropic-messages",
        ),
        "google": ProviderDefaults(
            label="Google",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            api="google-generative-ai",
        ),
        # The base URL pins us-east-1 only when a mapping does not override it;
        # region otherwise follows the mapping's base_url or an inference
        # profile ARN in native_model_id.
        "amazon-bedrock": ProviderDefaults(
            label="Amazon Bedrock",
            base_url="https://bedrock-runtime.us-east-1.amazonaws.com",
            api="bedrock-converse-stream",
        ),
        # One Foundry resource serves OpenAI deployments under /openai/v1 and
        # Claude deployments under /anthropic; each mapping's api picks the
        # path and the credential endpoint picks the host.
        "azure": ProviderDefaults(
            label="Microsoft Azure",
            base_url=None,
            api="azure-openai-responses",
            endpoint_from_credential=True,
        ),
    }
)

_PROVIDER_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,119}$")


def _builtin(provider: str) -> ProviderDefaults | Gateway | None:
    normalized = provider.strip().lower()
    return _PROVIDER_DEFAULTS.get(normalized) or GATEWAYS.get(normalized)


def provider_label(provider: str) -> str:
    normalized = provider.strip().lower()
    defaults = _builtin(normalized)
    if defaults is not None:
        return defaults.label
    return (
        " ".join(part.capitalize() for part in re.split(r"[-_.]+", normalized) if part)
        or normalized
    )


def is_builtin_provider(provider: str) -> bool:
    return _builtin(provider) is not None


def normalize_provider_name(provider: str) -> str:
    name = provider.strip().lower()
    validate_provider_name(name, label="Routing provider")
    return name


def validate_provider_name(value: str, *, label: str) -> None:
    if not _PROVIDER_PATTERN.fullmatch(value):
        raise ValueError(
            f"{label} must start with a lowercase letter and contain only lowercase letters, numbers, '.', '_', or '-'."
        )


def default_api(provider: str) -> str:
    defaults = _builtin(provider)
    return defaults.api if defaults is not None else "openai-completions"


def default_base_url(provider: str) -> str | None:
    defaults = _builtin(provider)
    return defaults.base_url if defaults is not None else None


def endpoint_from_credential(provider: str) -> bool:
    defaults = _PROVIDER_DEFAULTS.get(provider.strip().lower())
    return defaults is not None and defaults.endpoint_from_credential
