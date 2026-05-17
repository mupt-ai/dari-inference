from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import bootstrap
from tests.helpers import build_settings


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
        def __init__(self, *, root: str, upload_base_url: str | None) -> None:
            captured["filesystem_root"] = root
            captured["filesystem_upload_base_url"] = upload_base_url

    class FakeStorageClient:
        pass

    class FakeGcsObjectStore:
        def __init__(self, *, client: object, upload_url_ttl: object) -> None:
            captured["gcs_client"] = client
            captured["gcs_upload_url_ttl"] = upload_url_ttl

    monkeypatch.setattr(bootstrap, "FileSystemObjectStore", FakeFileSystemStore)
    monkeypatch.setattr(bootstrap.storage, "Client", FakeStorageClient)
    monkeypatch.setattr(bootstrap, "GcsObjectStore", FakeGcsObjectStore)

    filesystem_store = bootstrap.build_object_store(
        build_settings(
            source_snapshot_store_backend="filesystem",
            source_snapshot_filesystem_root=str(tmp_path),
            public_api_base_url="https://api.example.test",
        )
    )
    gcs_store = bootstrap.build_object_store(
        build_settings(source_snapshot_store_backend="gcs")
    )

    assert isinstance(filesystem_store, FakeFileSystemStore)
    assert captured["filesystem_root"] == str(tmp_path)
    assert captured["filesystem_upload_base_url"] == "https://api.example.test"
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


def test_build_credential_cipher_kms_and_prepared_runtime_e2b_branches(
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeKmsClient:
        pass

    class FakeCipher:
        def __init__(self, key_name: str, *, client: object) -> None:
            captured["key_name"] = key_name
            captured["client"] = client

    class FakeE2BPreparedRuntimeBuilder:
        pass

    monkeypatch.setattr(bootstrap.kms, "KeyManagementServiceClient", FakeKmsClient)
    monkeypatch.setattr(bootstrap, "GoogleKmsCredentialCipher", FakeCipher)
    monkeypatch.setattr(
        bootstrap,
        "E2BPreparedRuntimeBuilder",
        FakeE2BPreparedRuntimeBuilder,
    )

    cipher = bootstrap.build_credential_cipher(
        build_settings(
            credentials_cipher_backend="kms",
            credentials_kms_key_name="projects/p/locations/l/keyRings/r/cryptoKeys/k",
        )
    )
    builder = bootstrap.build_prepared_runtime_builder(
        build_settings(prepared_runtime_builder_backend="e2b")
    )

    assert cipher.__class__ is FakeCipher
    assert captured["key_name"] == "projects/p/locations/l/keyRings/r/cryptoKeys/k"
    assert isinstance(captured["client"], FakeKmsClient)
    assert isinstance(builder, FakeE2BPreparedRuntimeBuilder)
