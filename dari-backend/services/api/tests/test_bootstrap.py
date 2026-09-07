from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import bootstrap
from tests.helpers import build_settings


_TASK_SETTINGS = {
    "google_cloud_project": "dari-test",
    "billing_tasks_location": "us-central1",
    "metronome_delivery_task_queue": "dari-metronome-deliver-test",
    "billing_task_oidc_service_account_email": (
        "dari-billing-tasks@dari-test.iam.gserviceaccount.com"
    ),
    "public_api_base_url": "https://api.test.dari.dev",
}


class _FakeCloudTasksGateway:
    instances: list[_FakeCloudTasksGateway] = []

    def __init__(self) -> None:
        self.closed = False
        type(self).instances.append(self)

    async def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _isolate_bootstrap_from_application_default_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeCloudTasksGateway.instances = []
    monkeypatch.setattr(bootstrap, "CloudTasksGateway", _FakeCloudTasksGateway)


@pytest.mark.asyncio
async def test_legacy_policy_builds_no_cloud_tasks_client() -> None:
    dependencies = await bootstrap.build_api_dependencies(build_settings())
    try:
        assert dependencies.cloud_tasks is None
        assert dependencies.billing_task_oidc_verifier is None
        assert _FakeCloudTasksGateway.instances == []
    finally:
        await bootstrap.close_api_dependencies(dependencies)


@pytest.mark.asyncio
async def test_non_legacy_policy_builds_the_task_handoff_and_closes_it() -> None:
    dependencies = await bootstrap.build_api_dependencies(
        build_settings(billing_policy_version="savings_v1", **_TASK_SETTINGS)
    )
    assert dependencies.cloud_tasks is _FakeCloudTasksGateway.instances[0]
    assert dependencies.billing_task_oidc_verifier is not None

    await bootstrap.close_api_dependencies(dependencies)

    assert _FakeCloudTasksGateway.instances[0].closed is True


@pytest.mark.asyncio
async def test_dependency_close_disposes_engine_when_cloud_tasks_close_fails() -> None:
    closed: list[str] = []

    class FakeEngine:
        async def dispose(self) -> None:
            closed.append("engine")

    class FailingCloudTasks:
        async def close(self) -> None:
            closed.append("cloud-tasks")
            raise RuntimeError("cloud tasks close failed")

    dependencies = SimpleNamespace(engine=FakeEngine(), cloud_tasks=FailingCloudTasks())

    with pytest.raises(RuntimeError, match="cloud tasks close failed"):
        await bootstrap.close_api_dependencies(dependencies)  # type: ignore[arg-type]

    assert closed == ["cloud-tasks", "engine"]


def test_build_engine_delegates_to_postgres_engine_builder(monkeypatch) -> None:
    fake_engine = SimpleNamespace(name="postgres-engine")
    monkeypatch.setattr(bootstrap, "build_async_engine", lambda: fake_engine)

    assert (
        bootstrap.build_engine(build_settings(database_backend="postgres"))
        is fake_engine
    )


@pytest.mark.asyncio
async def test_initialize_database_non_sqlite_backend_is_noop() -> None:
    class FailingEngine:
        def begin(self):  # noqa: ANN201
            raise AssertionError("should not open a connection")

    await bootstrap.initialize_database_if_needed(
        build_settings(database_backend="postgres"),
        engine=FailingEngine(),  # type: ignore[arg-type]
    )


def test_build_object_store_filesystem_and_gcs_branches(monkeypatch, tmp_path) -> None:
    captured: dict[str, object] = {}

    class FakeFileSystemStore:
        def __init__(self, *, root: str) -> None:
            captured["filesystem_root"] = root

    class FakeStorageClient:
        pass

    class FakeGcsObjectStore:
        def __init__(self, *, client: object) -> None:
            captured["gcs_client"] = client

    monkeypatch.setattr(bootstrap, "FileSystemObjectStore", FakeFileSystemStore)
    monkeypatch.setattr(bootstrap.storage, "Client", FakeStorageClient)
    monkeypatch.setattr(bootstrap, "GcsObjectStore", FakeGcsObjectStore)

    filesystem_store = bootstrap.build_object_store(
        build_settings(
            object_store_backend="filesystem",
            object_store_filesystem_root=str(tmp_path),
        )
    )
    gcs_store = bootstrap.build_object_store(
        build_settings(object_store_backend="gcs")
    )

    assert isinstance(filesystem_store, FakeFileSystemStore)
    assert captured["filesystem_root"] == str(tmp_path)
    assert isinstance(gcs_store, FakeGcsObjectStore)
    assert isinstance(captured["gcs_client"], FakeStorageClient)


def test_build_billing_service_requires_webhook_and_builds_stripe_client(
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeStripeClient:
        def __init__(self, *, secret_key: str, webhook_secret: str) -> None:
            captured["secret_key"] = secret_key
            captured["webhook_secret"] = webhook_secret

    monkeypatch.setattr(bootstrap, "StripeSdkCheckoutClient", FakeStripeClient)

    with pytest.raises(ValueError, match="STRIPE_WEBHOOK_SECRET"):
        bootstrap.build_billing_service(
            build_settings(stripe_secret_key="sk_test", stripe_webhook_secret=None)
        )

    service = bootstrap.build_billing_service(
        build_settings(
            stripe_secret_key="sk_test",
            stripe_webhook_secret="whsec_test",
            stripe_monthly_subscription_price_id="price_123",
        )
    )

    assert service._stripe_client.__class__ is FakeStripeClient
    assert captured == {"secret_key": "sk_test", "webhook_secret": "whsec_test"}


def test_build_credential_cipher_kms_branch(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeKmsClient:
        pass

    class FakeCipher:
        def __init__(self, key_name: str, *, client: object) -> None:
            captured["key_name"] = key_name
            captured["client"] = client

    monkeypatch.setattr(bootstrap.kms, "KeyManagementServiceClient", FakeKmsClient)
    monkeypatch.setattr(bootstrap, "GoogleKmsCredentialCipher", FakeCipher)

    cipher = bootstrap.build_credential_cipher(
        build_settings(
            credentials_cipher_backend="kms",
            credentials_kms_key_name="projects/p/locations/l/keyRings/r/cryptoKeys/k",
        )
    )
    assert cipher.__class__ is FakeCipher
    assert captured["key_name"] == "projects/p/locations/l/keyRings/r/cryptoKeys/k"
    assert isinstance(captured["client"], FakeKmsClient)
