"""Unit tests for `ManagedCredentialResolver`."""

from __future__ import annotations

import pytest

from agent_host.application import OrganizationCredentialNotFoundError
from agent_host.contracts import ResolvedOrganizationCredential
from agent_host.execution import (
    ManagedCredentialResolver,
    ManagedKeyConfig,
    ResolvedCredential,
)


class _FakeOrganizationResolver:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential:
        del organization_id, touch_last_used
        if name not in self._values:
            raise OrganizationCredentialNotFoundError(
                f"Missing credentials for this organization: {name}"
            )
        return ResolvedOrganizationCredential(name=name, value=self._values[name])

    async def resolve_many(
        self,
        organization_id: str,
        names,
        *,
        touch_last_used: bool = True,
    ):
        del organization_id, touch_last_used
        missing = [name for name in names if name not in self._values]
        if missing:
            raise OrganizationCredentialNotFoundError(
                "Missing credentials for this organization: " + ", ".join(missing)
            )
        return {
            name: ResolvedOrganizationCredential(name=name, value=self._values[name])
            for name in names
        }


@pytest.mark.anyio
async def test_resolve_one_returns_org_credential_as_not_managed() -> None:
    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({"FIREWORKS_API_KEY": "user-key"}),
        ManagedKeyConfig(fireworks_api_key="managed-key"),
    )
    credential = await resolver.resolve_one("org_1", "FIREWORKS_API_KEY")
    assert credential == ResolvedCredential(
        name="FIREWORKS_API_KEY",
        value="user-key",
        managed=False,
    )


@pytest.mark.anyio
async def test_resolve_one_falls_back_to_managed_for_known_slot() -> None:
    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({}),
        ManagedKeyConfig(fireworks_api_key="managed-key"),
    )
    credential = await resolver.resolve_one("org_1", "FIREWORKS_API_KEY")
    assert credential.value == "managed-key"
    assert credential.managed is True


@pytest.mark.anyio
async def test_resolve_one_raises_for_unknown_slot() -> None:
    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({}),
        ManagedKeyConfig(fireworks_api_key="managed-key"),
    )
    with pytest.raises(OrganizationCredentialNotFoundError):
        await resolver.resolve_one("org_1", "CUSTOM_USER_SECRET")


@pytest.mark.anyio
async def test_resolve_one_raises_when_managed_slot_not_configured() -> None:
    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({}),
        ManagedKeyConfig(),
    )
    with pytest.raises(OrganizationCredentialNotFoundError):
        await resolver.resolve_one("org_1", "FIREWORKS_API_KEY")


@pytest.mark.anyio
async def test_empty_managed_keys_are_treated_as_not_configured() -> None:
    config = ManagedKeyConfig(
        fireworks_api_key="  ",
        openai_api_key="",
        anthropic_api_key="  ",
        meta_ai_api_key="",
        xai_api_key=" ",
    )
    assert config.managed_key_for("FIREWORKS_API_KEY") is None
    assert config.managed_key_for("OPENAI_API_KEY") is None
    assert config.managed_key_for("ANTHROPIC_API_KEY") is None
    assert config.managed_key_for("META_AI_API_KEY") is None
    assert config.managed_key_for("XAI_API_KEY") is None

    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({}),
        config,
    )
    with pytest.raises(OrganizationCredentialNotFoundError):
        await resolver.resolve_one("org_1", "FIREWORKS_API_KEY")


@pytest.mark.anyio
async def test_resolve_many_mixes_user_and_managed_slots() -> None:
    resolver = ManagedCredentialResolver(
        _FakeOrganizationResolver({"CUSTOM_USER_SECRET": "user-secret"}),
        ManagedKeyConfig(
            fireworks_api_key="managed-fireworks",
            openai_api_key="managed-openai",
            anthropic_api_key="managed-anthropic",
            meta_ai_api_key="managed-meta",
            xai_api_key="managed-xai",
        ),
    )
    resolved = await resolver.resolve_many(
        "org_1",
        [
            "FIREWORKS_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "META_AI_API_KEY",
            "XAI_API_KEY",
            "CUSTOM_USER_SECRET",
        ],
    )
    assert resolved["FIREWORKS_API_KEY"].value == "managed-fireworks"
    assert resolved["FIREWORKS_API_KEY"].managed is True
    assert resolved["OPENAI_API_KEY"].value == "managed-openai"
    assert resolved["OPENAI_API_KEY"].managed is True
    assert resolved["ANTHROPIC_API_KEY"].value == "managed-anthropic"
    assert resolved["ANTHROPIC_API_KEY"].managed is True
    assert resolved["META_AI_API_KEY"].value == "managed-meta"
    assert resolved["META_AI_API_KEY"].managed is True
    assert resolved["XAI_API_KEY"].value == "managed-xai"
    assert resolved["XAI_API_KEY"].managed is True
    assert resolved["CUSTOM_USER_SECRET"].value == "user-secret"
    assert resolved["CUSTOM_USER_SECRET"].managed is False
