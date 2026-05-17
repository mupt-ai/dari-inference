"""Tests for the PostHog wrapper."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
import builtins
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from agent_host.observability import posthog as posthog_module
from agent_host.observability.posthog import (
    ORGANIZATION_GROUP_TYPE,
    capture,
    capture_async,
    group_identify,
    group_identify_async,
    identify_user,
    identify_user_async,
    init_posthog,
    is_enabled,
)


@dataclass(slots=True)
class _FakeClient:
    captures: list[dict[str, Any]] = field(default_factory=list)
    sets: list[dict[str, Any]] = field(default_factory=list)
    group_identifies: list[dict[str, Any]] = field(default_factory=list)

    def capture(self, **kwargs: Any) -> None:
        self.captures.append(kwargs)

    def set(self, **kwargs: Any) -> None:
        self.sets.append(kwargs)

    def group_identify(self, **kwargs: Any) -> None:
        self.group_identifies.append(kwargs)


@pytest.fixture
def fake_client() -> Iterator[_FakeClient]:
    """Install a fake PostHog client and restore the real state on teardown."""
    original_client = posthog_module._client
    fake = _FakeClient()
    posthog_module._client = fake
    try:
        yield fake
    finally:
        posthog_module._client = original_client


def test_capture_without_client_is_noop() -> None:
    """Events dispatched while uninitialized are dropped silently."""
    original_client = posthog_module._client
    posthog_module._client = None
    try:
        # No exception, no client, no work.
        capture("event", distinct_id="usr_1")
    finally:
        posthog_module._client = original_client


def test_init_posthog_uses_sync_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    created: dict[str, Any] = {}

    class _FakePosthog:
        def __init__(self, **kwargs: Any) -> None:
            created.update(kwargs)

    original_client = posthog_module._client
    posthog_module._client = None
    monkeypatch.setitem(
        sys.modules,
        "posthog",
        SimpleNamespace(Posthog=_FakePosthog),
    )
    try:
        init_posthog(api_key="phc_test", host="https://us.i.posthog.com")
    finally:
        posthog_module._client = original_client

    assert created == {
        "project_api_key": "phc_test",
        "host": "https://us.i.posthog.com",
        "sync_mode": True,
        "timeout": 2,
    }


def test_init_posthog_import_failure_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    original_client = posthog_module._client
    posthog_module._client = None
    original_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "posthog":
            raise ImportError("missing posthog")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        init_posthog(api_key="phc_test")
        assert is_enabled() is False
    finally:
        posthog_module._client = original_client


def test_capture_sends_distinct_id_and_properties(fake_client: _FakeClient) -> None:
    capture(
        "publish.started",
        distinct_id="usr_alice",
        properties={"agent_id": "agt_1"},
    )

    assert len(fake_client.captures) == 1
    payload = fake_client.captures[0]
    assert payload["distinct_id"] == "usr_alice"
    assert payload["event"] == "publish.started"
    assert payload["properties"] == {"agent_id": "agt_1"}
    assert payload["groups"] is None


@pytest.mark.asyncio
async def test_async_helpers_dispatch_without_blocking_loop(
    fake_client: _FakeClient,
) -> None:
    await capture_async("publish.started", distinct_id="usr_alice")
    await identify_user_async(user_id="usr_alice", email="alice@example.com")
    await group_identify_async(group_type=ORGANIZATION_GROUP_TYPE, group_key="org_acme")

    assert fake_client.captures[0]["event"] == "publish.started"
    assert fake_client.sets[0]["distinct_id"] == "usr_alice"
    assert fake_client.group_identifies[0]["group_key"] == "org_acme"


def test_capture_with_organization_id_adds_group_and_property(
    fake_client: _FakeClient,
) -> None:
    """When org_id is supplied, the event gets a $groups entry + an org property."""
    capture(
        "publish.completed",
        distinct_id="usr_alice",
        properties={"agent_id": "agt_1"},
        organization_id="org_acme",
    )

    payload = fake_client.captures[0]
    assert payload["groups"] == {ORGANIZATION_GROUP_TYPE: "org_acme"}
    assert payload["properties"] == {
        "agent_id": "agt_1",
        "organization_id": "org_acme",
    }


def test_capture_does_not_mutate_caller_properties(fake_client: _FakeClient) -> None:
    """The wrapper copies the caller's properties dict before enriching."""
    caller_properties = {"agent_id": "agt_1"}
    capture(
        "publish.completed",
        distinct_id="usr_alice",
        properties=caller_properties,
        organization_id="org_acme",
    )
    assert caller_properties == {"agent_id": "agt_1"}


def test_capture_swallows_client_errors() -> None:
    """A failing client must not raise into callers."""

    class _RaisingClient:
        def capture(self, **_: Any) -> None:
            raise RuntimeError("posthog down")

    original_client = posthog_module._client
    posthog_module._client = _RaisingClient()
    try:
        capture("publish.failed", distinct_id="usr_alice")
    finally:
        posthog_module._client = original_client


def test_identify_user_sets_email_and_display_name(fake_client: _FakeClient) -> None:
    identify_user(
        user_id="usr_alice",
        email="alice@example.com",
        display_name="Alice",
    )

    assert len(fake_client.sets) == 1
    payload = fake_client.sets[0]
    assert payload["distinct_id"] == "usr_alice"
    assert payload["properties"] == {"email": "alice@example.com", "name": "Alice"}


def test_identify_user_without_properties_is_noop(
    fake_client: _FakeClient,
) -> None:
    """With nothing to set, skip the SDK call entirely — posthog set() would no-op anyway."""
    identify_user(user_id="usr_alice")

    assert fake_client.sets == []


def test_identify_user_without_client_is_noop() -> None:
    original_client = posthog_module._client
    posthog_module._client = None
    try:
        identify_user(user_id="usr_alice", email="alice@example.com")
    finally:
        posthog_module._client = original_client


def test_group_identify_passes_properties(fake_client: _FakeClient) -> None:
    group_identify(
        group_type=ORGANIZATION_GROUP_TYPE,
        group_key="org_acme",
        properties={"name": "Acme", "slug": "acme"},
    )

    assert fake_client.group_identifies == [
        {
            "group_type": ORGANIZATION_GROUP_TYPE,
            "group_key": "org_acme",
            "properties": {"name": "Acme", "slug": "acme"},
        }
    ]


def test_group_identify_defaults_properties_to_empty_dict(
    fake_client: _FakeClient,
) -> None:
    group_identify(group_type=ORGANIZATION_GROUP_TYPE, group_key="org_acme")
    assert fake_client.group_identifies[0]["properties"] == {}


def test_identify_and_group_identify_swallow_client_errors() -> None:
    class _RaisingClient:
        def set(self, **_: Any) -> None:
            raise RuntimeError("set failed")

        def group_identify(self, **_: Any) -> None:
            raise RuntimeError("group failed")

    original_client = posthog_module._client
    posthog_module._client = _RaisingClient()
    try:
        identify_user(user_id="usr_alice", email="alice@example.com")
        group_identify(group_type=ORGANIZATION_GROUP_TYPE, group_key="org_acme")
    finally:
        posthog_module._client = original_client
