from __future__ import annotations

from datetime import timedelta

import pytest
from google.auth import credentials as google_auth_credentials

from agent_host.execution import GcsSourceSnapshotObjectStore


class _FakeBlob:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def generate_signed_url(self, **kwargs: object) -> str:
        self.calls.append(kwargs)
        return "https://signed.example/upload"


class _FakeBucket:
    def __init__(self, blob: _FakeBlob) -> None:
        self._blob = blob

    def blob(self, object_key: str) -> _FakeBlob:
        assert object_key == "snapshots/test.tar.gz"
        return self._blob


class _FakeTokenCredentials:
    def __init__(self) -> None:
        self.service_account_email = "default"
        self.token: str | None = None
        self.refresh_calls = 0

    @property
    def valid(self) -> bool:
        return self.token is not None

    def refresh(self, request: object) -> None:
        assert request is not None
        self.refresh_calls += 1
        self.service_account_email = "agent-host-runtime@example.com"
        self.token = "ya29.test-token"


class _FakeSigningCredentials(
    google_auth_credentials.Credentials, google_auth_credentials.Signing
):
    def __init__(self) -> None:
        super().__init__()
        self.refresh_calls = 0

    @property
    def valid(self) -> bool:
        return True

    @property
    def signer(self) -> object | None:
        return None

    @property
    def signer_email(self) -> str:
        return "agent-host-runtime@example.com"

    def refresh(self, request: object) -> None:
        del request
        self.refresh_calls += 1

    def sign_bytes(self, message: bytes) -> bytes:
        del message
        return b"signature"


class _FakeClient:
    def __init__(self, credentials: object, blob: _FakeBlob) -> None:
        self._credentials = credentials
        self._blob = blob

    def bucket(self, bucket_name: str) -> _FakeBucket:
        assert bucket_name == "test-bucket"
        return _FakeBucket(self._blob)


@pytest.mark.asyncio
async def test_gcs_signed_upload_uses_access_token_for_non_signing_credentials() -> (
    None
):
    blob = _FakeBlob()
    credentials = _FakeTokenCredentials()
    store = GcsSourceSnapshotObjectStore(
        client=_FakeClient(credentials, blob),
        upload_url_ttl=timedelta(minutes=5),
    )

    signed_upload = await store.create_signed_upload(
        bucket="test-bucket",
        object_key="snapshots/test.tar.gz",
        content_type="application/gzip",
        size_bytes=123,
    )

    assert signed_upload.upload_url == "https://signed.example/upload"
    assert signed_upload.upload_headers == {"Content-Type": "application/gzip"}
    assert credentials.refresh_calls == 1
    assert blob.calls == [
        {
            "version": "v4",
            "expiration": signed_upload.expires_at,
            "method": "PUT",
            "content_type": "application/gzip",
            "service_account_email": "agent-host-runtime@example.com",
            "access_token": "ya29.test-token",
        }
    ]


@pytest.mark.asyncio
async def test_gcs_signed_upload_keeps_direct_signing_credentials_path() -> None:
    blob = _FakeBlob()
    credentials = _FakeSigningCredentials()
    store = GcsSourceSnapshotObjectStore(
        client=_FakeClient(credentials, blob),
        upload_url_ttl=timedelta(minutes=5),
    )

    signed_upload = await store.create_signed_upload(
        bucket="test-bucket",
        object_key="snapshots/test.tar.gz",
        content_type="application/gzip",
        size_bytes=123,
    )

    assert signed_upload.upload_url == "https://signed.example/upload"
    assert credentials.refresh_calls == 0
    assert blob.calls == [
        {
            "version": "v4",
            "expiration": signed_upload.expires_at,
            "method": "PUT",
            "content_type": "application/gzip",
        }
    ]
