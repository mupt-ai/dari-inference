from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.cloud import kms

from app import bootstrap
from app.bootstrap import (
    build_worker_dependencies,
    build_credential_cipher,
    build_object_store,
    build_prepared_runtime_builder,
)
from app.settings import Settings
import app.worker as worker_module


def _settings(**overrides: object) -> Settings:
    values = {
        "credentials_cipher_backend": "insecure",
        "temporal_address": "localhost:7233",
        "temporal_namespace": "default",
        "source_snapshot_store_backend": "memory",
    }
    values.update(overrides)
    return Settings(**values)


def test_build_credential_cipher_creates_kms_client(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeKmsClient:
        pass

    class FakeCipher:
        def __init__(self, key_name: str, *, client: object) -> None:
            captured["key_name"] = key_name
            captured["client"] = client

    monkeypatch.setattr(kms, "KeyManagementServiceClient", FakeKmsClient)
    monkeypatch.setattr(bootstrap, "GoogleKmsCredentialCipher", FakeCipher)

    settings = Settings(
        credentials_cipher_backend="kms",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        credentials_kms_key_name=(
            "projects/test/locations/us-central1/keyRings/test/cryptoKeys/runtime"
        ),
        source_snapshot_store_backend="memory",
    )

    build_credential_cipher(settings)

    assert captured["key_name"] == (
        "projects/test/locations/us-central1/keyRings/test/cryptoKeys/runtime"
    )
    assert isinstance(captured["client"], FakeKmsClient)


def test_build_credential_cipher_uses_insecure_cipher_for_local_backend() -> None:
    assert bootstrap.build_credential_cipher(_settings()).__class__.__name__ == (
        "InsecureTestCredentialCipher"
    )


def test_build_credential_cipher_requires_kms_key_for_kms_backend() -> None:
    with pytest.raises(RuntimeError, match="CREDENTIALS_KMS_KEY_NAME"):
        build_credential_cipher(
            SimpleNamespace(
                credentials_cipher_backend="kms",
                credentials_kms_key_name=None,
            )
        )


def test_build_prepared_runtime_builder_selects_backend(monkeypatch) -> None:
    class FakeMemoryBuilder:
        pass

    class FakeModalBuilder:
        pass

    class FakeE2BBuilder:
        pass

    monkeypatch.setattr(bootstrap, "InMemoryPreparedRuntimeBuilder", FakeMemoryBuilder)
    monkeypatch.setattr(bootstrap, "ModalPreparedRuntimeBuilder", FakeModalBuilder)
    monkeypatch.setattr(bootstrap, "E2BPreparedRuntimeBuilder", FakeE2BBuilder)

    assert isinstance(
        build_prepared_runtime_builder(
            _settings(prepared_runtime_builder_backend="memory")
        ),
        FakeMemoryBuilder,
    )
    assert isinstance(
        build_prepared_runtime_builder(
            _settings(prepared_runtime_builder_backend="modal")
        ),
        FakeModalBuilder,
    )
    assert isinstance(
        build_prepared_runtime_builder(
            _settings(prepared_runtime_builder_backend="e2b")
        ),
        FakeE2BBuilder,
    )


def test_settings_normalizes_routing_base_url() -> None:
    settings = _settings(routing_base_url=" https://routing.example/ ")

    assert settings.routing_base_url == "https://routing.example"


def test_build_object_store_selects_backend(monkeypatch, tmp_path) -> None:
    captured: dict[str, object] = {}

    class FakeMemoryStore:
        pass

    class FakeFileSystemStore:
        def __init__(self, *, root: str) -> None:
            captured["filesystem_root"] = root

    class FakeGcsClient:
        pass

    class FakeGcsStore:
        def __init__(self, *, client: object, upload_url_ttl: object) -> None:
            captured["gcs_client"] = client
            captured["upload_url_ttl"] = upload_url_ttl

    monkeypatch.setattr(bootstrap, "InMemoryObjectStore", FakeMemoryStore)
    monkeypatch.setattr(bootstrap, "FileSystemObjectStore", FakeFileSystemStore)
    monkeypatch.setattr(bootstrap.storage, "Client", FakeGcsClient)
    monkeypatch.setattr(bootstrap, "GcsObjectStore", FakeGcsStore)

    assert isinstance(build_object_store(_settings()), FakeMemoryStore)
    assert isinstance(
        build_object_store(
            _settings(
                source_snapshot_store_backend="filesystem",
                source_snapshot_bucket="snapshots",
                source_snapshot_filesystem_root=str(tmp_path),
            )
        ),
        FakeFileSystemStore,
    )
    assert captured["filesystem_root"] == str(tmp_path)

    assert isinstance(
        build_object_store(
            _settings(
                source_snapshot_store_backend="gcs",
                source_snapshot_bucket="snapshots",
            )
        ),
        FakeGcsStore,
    )
    assert isinstance(captured["gcs_client"], FakeGcsClient)


def test_build_worker_dependencies_wires_in_memory_local_stack(monkeypatch) -> None:
    fake_engine = SimpleNamespace(name="engine")
    fake_session_factory = SimpleNamespace(name="session_factory")

    monkeypatch.setattr(bootstrap, "build_async_engine", lambda: fake_engine)
    monkeypatch.setattr(
        bootstrap,
        "build_async_session_factory",
        lambda engine: fake_session_factory,
    )

    dependencies = build_worker_dependencies(
        _settings(
            session_sandbox_backend="local",
            source_snapshot_bucket="snapshots",
            public_api_base_url="https://api.example.test",
        ),
        temporal_client="temporal-client",  # type: ignore[arg-type]
    )

    activities = dependencies.activities
    assert dependencies.engine is fake_engine
    assert activities._session_factory is fake_session_factory
    assert activities._temporal_client == "temporal-client"


@pytest.mark.asyncio
async def test_worker_main_wires_temporal_worker_and_cleans_up(monkeypatch) -> None:
    calls: list[str] = []
    captured: dict[str, object] = {}

    async def fake_connect_temporal_client(**kwargs: object) -> object:
        captured["temporal_connect"] = kwargs
        return "temporal-client"

    class FakeEngine:
        async def dispose(self) -> None:
            calls.append("engine.dispose")

    activities = SimpleNamespace(
        claim_next_queued_message=object(),
        prepare_session_execution=object(),
        provision_session_sandbox=object(),
        runtime_advance=object(),
        run_provider_call=object(),
        persist_runtime_progress=object(),
        persist_runtime_events=object(),
        persist_external_tool_request=object(),
        deliver_tool_call_webhook=object(),
        record_webhook_delivery_failed=object(),
        record_provider_cost=object(),
        run_tool_call=object(),
        suspend_session_sandbox_if_present=object(),
        complete_processed_message=object(),
        publish_starter_agent=object(),
        mark_starter_agent_publish_failed=object(),
    )
    dependencies = SimpleNamespace(engine=FakeEngine(), activities=activities)

    class FakeWorker:
        def __init__(self, *args: object, **kwargs: object) -> None:
            captured["worker_args"] = args
            captured["worker_kwargs"] = kwargs

        async def run(self) -> None:
            calls.append("worker.run")

    class FakeHeartbeatTask:
        def cancel(self) -> None:
            calls.append("heartbeat.cancel")

    monkeypatch.setattr(
        worker_module, "connect_temporal_client", fake_connect_temporal_client
    )
    monkeypatch.setattr(
        worker_module,
        "build_worker_dependencies",
        lambda settings, *, temporal_client: dependencies,
    )
    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    monkeypatch.setattr(
        worker_module,
        "start_health_server",
        lambda port: calls.append(f"health:{port}"),
    )
    monkeypatch.setattr(
        worker_module,
        "init_sentry",
        lambda **kwargs: captured.setdefault("sentry", kwargs),
    )
    monkeypatch.setattr(
        worker_module,
        "init_posthog",
        lambda **kwargs: captured.setdefault("posthog", kwargs),
    )
    monkeypatch.setattr(
        worker_module, "shutdown_posthog", lambda: calls.append("posthog.shutdown")
    )
    monkeypatch.setattr(
        worker_module, "start_sentry_heartbeat", lambda **kwargs: FakeHeartbeatTask()
    )

    settings = _settings(
        health_port=9090,
        sentry_dsn="https://sentry.example/1",
        posthog_api_key="ph_test",
        temporal_task_queue="queue",
        max_concurrent_activities=7,
        max_concurrent_workflow_tasks=3,
    )

    await worker_module.main(settings)

    assert captured["temporal_connect"] == {
        "address": "localhost:7233",
        "namespace": "default",
        "api_key": None,
    }
    assert captured["worker_args"] == ("temporal-client",)
    assert captured["worker_kwargs"]["task_queue"] == "queue"
    assert len(captured["worker_kwargs"]["activities"]) == 16
    assert captured["worker_kwargs"]["max_concurrent_activities"] == 7
    assert captured["worker_kwargs"]["max_concurrent_workflow_tasks"] == 3
    assert calls == [
        "health:9090",
        "worker.run",
        "heartbeat.cancel",
        "posthog.shutdown",
        "engine.dispose",
    ]
