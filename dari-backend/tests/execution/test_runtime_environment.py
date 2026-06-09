from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest

from agent_host.application import RuntimeEnvironmentResolutionError
from agent_host.contracts import AgentManifest, SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME
from agent_host.db import Session
from agent_host.execution.managed_keys import ResolvedCredential
from agent_host.execution.runtime.environment import (
    GoogleKmsCredentialCipher,
    InsecureTestCredentialCipher,
    SessionRuntimeEnvironmentResolver,
    _load_manifest,
    _managed_key_for,
    _resolve_explicit_many,
    _resolve_explicit_one,
)


class _FakeSessionContext:
    def __init__(self, session: object) -> None:
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        return None


class _FakeSessionFactory:
    def __init__(self, session: object) -> None:
        self.session = session

    def __call__(self) -> _FakeSessionContext:
        return _FakeSessionContext(self.session)


class _FakeDbSession:
    def __init__(self, records: dict[tuple[object, str], object | None]) -> None:
        self.records = records

    async def get(self, model, key: str):
        return self.records.get((model, key))

    async def execute(self, statement):
        del statement
        return SimpleNamespace(scalars=lambda: [])


class _FakeResolver:
    def __init__(
        self,
        *,
        explicit: dict[str, str] | None = None,
        managed: dict[str, str] | None = None,
        raise_on_explicit: Exception | None = None,
    ) -> None:
        self.explicit = explicit or {}
        self.managed = managed or {}
        self.raise_on_explicit = raise_on_explicit
        self.calls: list[tuple[str, object, bool]] = []

    async def resolve_explicit_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool,
    ) -> ResolvedCredential:
        self.calls.append((organization_id, name, touch_last_used))
        if self.raise_on_explicit is not None:
            raise self.raise_on_explicit
        return ResolvedCredential(name=name, value=self.explicit[name], managed=False)

    async def resolve_explicit_many(
        self,
        organization_id: str,
        names: list[str],
        *,
        touch_last_used: bool,
    ) -> dict[str, ResolvedCredential]:
        self.calls.append((organization_id, tuple(names), touch_last_used))
        if self.raise_on_explicit is not None:
            raise self.raise_on_explicit
        return {
            name: ResolvedCredential(
                name=name, value=self.explicit[name], managed=False
            )
            for name in names
        }

    def managed_key_for(self, name: str) -> str | None:
        return self.managed.get(name)


class _FallbackResolver:
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool,
    ):
        return SimpleNamespace(
            name=f"{organization_id}:{name}:{touch_last_used}",
            value="one-value",
        )

    async def resolve_many(
        self,
        organization_id: str,
        names: list[str],
        *,
        touch_last_used: bool,
    ):
        return {
            name: SimpleNamespace(
                name=f"{organization_id}:{name}:{touch_last_used}",
                value=f"value-{name}",
            )
            for name in names
        }


class _FakeKmsClient:
    def __init__(self) -> None:
        self.encrypt_requests: list[dict] = []
        self.decrypt_requests: list[dict] = []

    def encrypt(self, *, request: dict):
        self.encrypt_requests.append(request)
        return SimpleNamespace(ciphertext=b"ciphertext")

    def decrypt(self, *, request: dict):
        self.decrypt_requests.append(request)
        return SimpleNamespace(plaintext=b"plaintext")


def _manifest(
    *,
    sandbox: dict[str, object] | None = None,
    llm: object = None,
) -> AgentManifest:
    payload: dict[str, object] = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "built_in_tools": [],
        "custom_tools": [],
    }
    if sandbox is not None:
        payload["sandbox"] = sandbox
    if llm is not None:
        payload["llm"] = llm
    return AgentManifest.from_mapping(payload)


def _resolver_service(
    resolver: object,
    *,
    context: tuple[str, AgentManifest, dict[str, str], str | None, dict | None],
    routing_internal_token: str | None = None,
) -> SessionRuntimeEnvironmentResolver:
    service = SessionRuntimeEnvironmentResolver(
        _FakeSessionFactory(object()),  # type: ignore[arg-type]
        credential_resolver=resolver,  # type: ignore[arg-type]
        credential_cipher=InsecureTestCredentialCipher(),
        routing_internal_token=routing_internal_token,
    )

    async def load_session_context(session_id: str):
        assert session_id == "sess_123"
        return context

    service._load_session_context = load_session_context  # type: ignore[method-assign]
    return service


@pytest.mark.asyncio
async def test_google_kms_cipher_encrypts_and_decrypts_with_base64_payloads() -> None:
    client = _FakeKmsClient()
    cipher = GoogleKmsCredentialCipher(
        "projects/p/locations/l/keyRings/r/cryptoKeys/k",
        client=client,  # type: ignore[arg-type]
    )

    assert cipher.key_name == "projects/p/locations/l/keyRings/r/cryptoKeys/k"
    assert await cipher.encrypt("secret") == base64.b64encode(b"ciphertext").decode(
        "ascii"
    )
    assert (
        await cipher.decrypt(
            base64.b64encode(b"ciphertext").decode("ascii"),
            key_name="kms-key",
        )
        == "plaintext"
    )
    assert client.encrypt_requests == [
        {
            "name": "projects/p/locations/l/keyRings/r/cryptoKeys/k",
            "plaintext": b"secret",
        }
    ]
    assert client.decrypt_requests == [{"name": "kms-key", "ciphertext": b"ciphertext"}]


@pytest.mark.asyncio
async def test_build_sandbox_environment_filters_llm_secrets_and_resolves_missing() -> (
    None
):
    manifest = _manifest(
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
            "env": {"STATIC": "1"},
            "secrets": [
                "CUSTOM_TOKEN",
                "OPENAI_API_KEY",
                SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
            ],
        },
        llm={"model": "openai/gpt-5.5", "api_key_secret": "OPENAI_API_KEY"},
    )
    resolver = _FakeResolver(explicit={"CUSTOM_TOKEN": "resolved-custom"})
    service = _resolver_service(
        resolver,
        context=(
            "org_123",
            manifest,
            {
                "SESSION_TOKEN": "runtime-session",
                "OPENAI_API_KEY": "runtime-llm",
                SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME: "override",
            },
            None,
            None,
        ),
    )

    assert await service.build_sandbox_environment("sess_123") == {
        "STATIC": "1",
        "CUSTOM_TOKEN": "resolved-custom",
        "SESSION_TOKEN": "runtime-session",
    }
    assert resolver.calls == [("org_123", ("CUSTOM_TOKEN",), True)]


@pytest.mark.asyncio
async def test_build_sandbox_environment_wraps_secret_resolution_errors() -> None:
    service = _resolver_service(
        _FakeResolver(raise_on_explicit=ValueError("bad secret")),
        context=(
            "org_123",
            _manifest(
                sandbox={
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "secrets": ["CUSTOM_TOKEN"],
                },
                llm={"model": "openai/gpt-5.5"},
            ),
            {},
            None,
            None,
        ),
    )

    with pytest.raises(RuntimeEnvironmentResolutionError, match="bad secret"):
        await service.build_sandbox_environment("sess_123")


@pytest.mark.asyncio
async def test_resolve_llm_credential_handles_override_managed_and_error_paths() -> (
    None
):
    override_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5"}),
            {SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME: "override-key"},
            None,
            None,
        ),
    )
    override = await override_service.resolve_llm_credential("sess_123")
    assert override.name == SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME
    assert override.value == "override-key"
    assert override.managed is False
    assert await override_service.resolve_llm_api_key("sess_123") == "override-key"

    runtime_secret_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5", "api_key_secret": "OPENAI_KEY"}),
            {"OPENAI_KEY": "runtime-key"},
            None,
            None,
        ),
    )
    runtime_secret = await runtime_secret_service.resolve_llm_credential("sess_123")
    assert runtime_secret.name == "OPENAI_KEY"
    assert runtime_secret.value == "runtime-key"
    assert runtime_secret.managed is False

    managed_service = _resolver_service(
        _FakeResolver(managed={"OPENAI_API_KEY": " managed-key "}),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5"}),
            {},
            None,
            None,
        ),
    )
    managed = await managed_service.resolve_llm_credential("sess_123")
    assert managed.name == "OPENAI_API_KEY"
    assert managed.value == "managed-key"
    assert managed.managed is True

    router_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5"}),
            {},
            None,
            {
                "agent_host": {
                    "model_backend": {"kind": "router", "router_id": "rtr_123"}
                }
            },
        ),
        routing_internal_token=" routing-token ",
    )
    router_credential = await router_service.resolve_llm_credential("sess_123")
    assert router_credential.name == "DARI_ROUTING_INTERNAL_TOKEN"
    assert router_credential.value == "routing-token"
    assert router_credential.managed is True
    assert router_credential.routing_router_id == "rtr_123"
    assert router_credential.routing_organization_id == "org_123"

    missing_router_token_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5"}),
            {},
            None,
            {
                "agent_host": {
                    "model_backend": {"kind": "router", "router_id": "rtr_123"}
                }
            },
        ),
    )
    with pytest.raises(
        RuntimeEnvironmentResolutionError, match="DARI_ROUTING_INTERNAL_TOKEN"
    ):
        await missing_router_token_service.resolve_llm_credential("sess_123")

    invalid_backend_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5"}),
            {},
            None,
            {"agent_host": {"model_backend": {"kind": "unknown"}}},
        ),
    )
    with pytest.raises(
        RuntimeEnvironmentResolutionError, match="kind must be 'direct' or 'router'"
    ):
        await invalid_backend_service.resolve_llm_credential("sess_123")

    no_llm_service = _resolver_service(
        _FakeResolver(),
        context=("org_123", SimpleNamespace(llm=None), {}, None, None),  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="manifest.llm"):
        await no_llm_service.resolve_llm_credential("sess_123")

    custom_base_service = _resolver_service(
        _FakeResolver(),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5", "base_url": "https://llm.test"}),
            {},
            None,
            None,
        ),
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="custom base_url"):
        await custom_base_service.resolve_llm_credential("sess_123")

    missing_managed_service = _resolver_service(
        _FakeResolver(),
        context=("org_123", _manifest(llm={"model": "openai/gpt-5.5"}), {}, None, None),
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="not configured"):
        await missing_managed_service.resolve_llm_credential("sess_123")

    explicit_error_service = _resolver_service(
        _FakeResolver(raise_on_explicit=ValueError("bad explicit")),
        context=(
            "org_123",
            _manifest(llm={"model": "openai/gpt-5.5", "api_key_secret": "OPENAI_KEY"}),
            {},
            None,
            None,
        ),
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="bad explicit"):
        await explicit_error_service.resolve_llm_credential("sess_123")


@pytest.mark.asyncio
async def test_session_context_and_resolution_helper_fallbacks() -> None:
    service = SessionRuntimeEnvironmentResolver(
        _FakeSessionFactory(_FakeDbSession({})),  # type: ignore[arg-type]
        credential_resolver=_FakeResolver(),  # type: ignore[arg-type]
        credential_cipher=InsecureTestCredentialCipher(),
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="Unknown session"):
        await service._load_session_context("sess_123")

    service = SessionRuntimeEnvironmentResolver(
        _FakeSessionFactory(
            _FakeDbSession(
                {
                    (
                        Session,
                        "sess_123",
                    ): SimpleNamespace(
                        version_id="ver_missing",
                        organization_id="org_123",
                        llm_id=None,
                    )
                }
            )
        ),  # type: ignore[arg-type]
        credential_resolver=_FakeResolver(),  # type: ignore[arg-type]
        credential_cipher=InsecureTestCredentialCipher(),
    )
    with pytest.raises(RuntimeEnvironmentResolutionError, match="missing version"):
        await service._load_session_context("sess_123")

    fallback = _FallbackResolver()
    one = await _resolve_explicit_one(
        fallback,  # type: ignore[arg-type]
        "org_123",
        "TOKEN",
        touch_last_used=True,
    )
    assert one == ResolvedCredential(
        name="org_123:TOKEN:True",
        value="one-value",
        managed=False,
    )
    many = await _resolve_explicit_many(
        fallback,  # type: ignore[arg-type]
        "org_123",
        ["A", "B"],
        touch_last_used=False,
    )
    assert many == {
        "A": ResolvedCredential(name="org_123:A:False", value="value-A", managed=False),
        "B": ResolvedCredential(name="org_123:B:False", value="value-B", managed=False),
    }
    assert _managed_key_for(
        SimpleNamespace(managed_key_for=lambda name: " value "), "X"
    )
    assert (
        _managed_key_for(SimpleNamespace(managed_key_for=lambda name: " "), "X") is None
    )
    assert _managed_key_for(object(), "X") is None

    with pytest.raises(RuntimeEnvironmentResolutionError, match="Manifest name"):
        _load_manifest(SimpleNamespace(manifest_json={"name": ""}))  # type: ignore[arg-type]
