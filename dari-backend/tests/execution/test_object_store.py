from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

import agent_host.execution.storage.object_store as object_store_module
from agent_host.execution.storage.object_store import (
    FileSystemObjectStore,
    GcsObjectStore,
    InMemoryObjectStore,
)


@pytest.mark.asyncio
async def test_in_memory_object_store_upload_tokens_and_chunks() -> None:
    store = InMemoryObjectStore(upload_base_url="http://api.test/")

    signed = await store.create_signed_upload(
        bucket="bucket",
        object_key="path/object.txt",
        content_type="text/plain",
        size_bytes=11,
    )
    token = signed.upload_url.rsplit("/", 1)[-1]

    await store.accept_upload_token(token, b"hello world")
    with pytest.raises(KeyError):
        await store.accept_upload_token(token, b"hello world")
    assert await store.get_object_metadata(
        bucket="bucket", object_key="path/object.txt"
    )
    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="path/object.txt", chunk_size=5
        )
    ] == [b"hello", b" worl", b"d"]

    await store.delete_object(bucket="bucket", object_key="path/object.txt")
    assert (
        await store.get_object_metadata(bucket="bucket", object_key="path/object.txt")
        is None
    )
    with pytest.raises(FileNotFoundError):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="path/object.txt"
            )
        ]
    wrong_size = await store.create_signed_upload(
        bucket="bucket",
        object_key="wrong-size.txt",
        content_type="text/plain",
        size_bytes=4,
    )
    with pytest.raises(ValueError, match="reserved snapshot size"):
        await store.accept_upload_token(
            wrong_size.upload_url.rsplit("/", 1)[-1], b"bad"
        )
    with pytest.raises(KeyError):
        await store.accept_upload_token(
            wrong_size.upload_url.rsplit("/", 1)[-1], b"bad"
        )
    with pytest.raises(KeyError):
        await store.accept_upload_token("", b"bad")
    with pytest.raises(KeyError):
        await store.upload_bytes("memory://upload/missing", b"bad")
    with pytest.raises(KeyError, match="Unknown upload URL"):
        await store.upload_bytes("https://api.test/upload/nope", b"bad")

    file_upload = await store.create_signed_upload(
        bucket="bucket",
        object_key="from-file.txt",
        content_type="text/plain",
        size_bytes=4,
    )
    file_token = file_upload.upload_url.rsplit("/", 1)[-1]
    assert store.upload_token_size_bytes(file_token) == 4
    with pytest.raises(ValueError, match="stream size changed"):
        await store.accept_upload_token_file(
            file_token,
            io.BytesIO(b"bad"),
            size_bytes=4,
        )

    duplicate = await store.create_signed_upload(
        bucket="bucket",
        object_key="dupe.txt",
        content_type="text/plain",
        size_bytes=4,
    )
    await store.write_object(
        bucket="bucket",
        object_key="dupe.txt",
        content_type="text/plain",
        payload=b"dupe",
    )
    with pytest.raises(FileExistsError, match="dupe.txt"):
        await store.accept_upload_token(
            duplicate.upload_url.rsplit("/", 1)[-1], b"dupe"
        )

    assert InMemoryObjectStore._extract_token("https://api.test/upload/nope") is None
    assert InMemoryObjectStore._extract_token("memory://upload/") is None


@pytest.mark.asyncio
async def test_file_system_object_store_round_trips_files(tmp_path) -> None:
    store = FileSystemObjectStore(root=tmp_path, upload_base_url="http://api.test")

    signed = await store.create_signed_upload(
        bucket="bucket",
        object_key="nested/object.txt",
        content_type="text/plain",
        size_bytes=5,
    )
    token = signed.upload_url.rsplit("/", 1)[-1]
    await store.accept_upload_token(token, b"hello")
    with pytest.raises(KeyError):
        await store.accept_upload_token(token, b"hello")
    await store.write_object_file(
        bucket="bucket",
        object_key="nested/file.txt",
        content_type="text/plain",
        fileobj=io.BytesIO(b"file-body"),
    )
    direct = await store.create_signed_upload(
        bucket="bucket",
        object_key="nested/direct.txt",
        content_type="text/plain",
        size_bytes=6,
    )
    direct_token = direct.upload_url.rsplit("/", 1)[-1]
    assert store.upload_token_size_bytes(direct_token) == 6
    await store.write_object(
        bucket="bucket",
        object_key="nested/direct.txt",
        content_type="text/plain",
        payload=b"direct",
    )

    assert (
        await store.get_object_metadata(bucket="bucket", object_key="nested/object.txt")
    ).size_bytes == 5
    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="nested/file.txt", chunk_size=4
        )
    ] == [b"file", b"-bod", b"y"]
    await store.delete_object(bucket="bucket", object_key="nested/object.txt")
    await store.delete_object(bucket="bucket", object_key="nested/missing.txt")
    assert (
        await store.get_object_metadata(bucket="bucket", object_key="missing") is None
    )

    duplicate = await store.create_signed_upload(
        bucket="bucket",
        object_key="nested/file.txt",
        content_type="text/plain",
        size_bytes=5,
    )
    with pytest.raises(FileExistsError):
        await store.accept_upload_token(
            duplicate.upload_url.rsplit("/", 1)[-1], b"again"
        )

    changed_stream = await store.create_signed_upload(
        bucket="bucket",
        object_key="nested/changed.txt",
        content_type="text/plain",
        size_bytes=5,
    )
    with pytest.raises(ValueError, match="stream size changed"):
        await store.accept_upload_token_file(
            changed_stream.upload_url.rsplit("/", 1)[-1],
            io.BytesIO(b"tiny"),
            size_bytes=5,
        )
    assert not (tmp_path / "bucket" / "nested" / "changed.txt").exists()

    with pytest.raises(KeyError):
        await store.accept_upload_token("missing", b"bad")
    with pytest.raises(FileNotFoundError):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="missing"
            )
        ]
    with pytest.raises(ValueError, match="stay within root"):
        store._path(bucket="bucket", object_key="../escape")


@pytest.mark.asyncio
async def test_gcs_object_store_sync_operations(monkeypatch) -> None:
    class FakeNotFound(Exception):
        pass

    class FakeBlob:
        def __init__(self) -> None:
            self.size = 12
            self.deleted = False
            self.uploads: list[object] = []
            self.download_error = False

        def delete(self) -> None:
            self.deleted = True

        def upload_from_string(self, payload: bytes, *, content_type: str) -> None:
            self.uploads.append(("string", payload, content_type))

        def upload_from_file(
            self, fileobj: object, *, rewind: bool, content_type: str
        ) -> None:
            self.uploads.append(("file", fileobj.read(), rewind, content_type))

        def download_as_bytes(self) -> bytes:
            if self.download_error:
                raise FakeNotFound("missing")
            return b"abcdef"

    class FakeBucket:
        def __init__(self, blob: FakeBlob) -> None:
            self.blob_ref = blob
            self.missing_metadata = False

        def blob(self, object_key: str) -> FakeBlob:
            return self.blob_ref

        def get_blob(self, object_key: str) -> FakeBlob | None:
            return None if self.missing_metadata else self.blob_ref

    class FakeClient:
        def __init__(self, bucket: FakeBucket) -> None:
            self.bucket_ref = bucket

        def bucket(self, bucket_name: str) -> FakeBucket:
            return self.bucket_ref

    blob = FakeBlob()
    bucket = FakeBucket(blob)
    store = GcsObjectStore(client=FakeClient(bucket))
    monkeypatch.setattr(store, "_get_not_found_error", lambda: FakeNotFound)

    assert (
        await store.get_object_metadata(bucket="bucket", object_key="object")
    ).size_bytes == 12
    bucket.missing_metadata = True
    assert await store.get_object_metadata(bucket="bucket", object_key="object") is None

    await store.write_object(
        bucket="bucket",
        object_key="object",
        content_type="text/plain",
        payload=b"payload",
    )
    await store.write_object_file(
        bucket="bucket",
        object_key="object",
        content_type="text/plain",
        fileobj=io.BytesIO(b"file"),
    )
    assert blob.uploads == [
        ("string", b"payload", "text/plain"),
        ("file", b"file", True, "text/plain"),
    ]

    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="object", chunk_size=2
        )
    ] == [b"ab", b"cd", b"ef"]
    await store.delete_object(bucket="bucket", object_key="object")
    assert blob.deleted is True

    blob.download_error = True
    with pytest.raises(FileNotFoundError, match="bucket/object"):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="object"
            )
        ]


def test_gcs_object_store_signed_url_credentials_and_errors(monkeypatch) -> None:
    class RefreshingCredentials:
        valid = False
        service_account_email = None
        token = None
        refreshed = False

        def refresh(self, request: object) -> None:
            self.refreshed = True
            self.service_account_email = "svc@example.test"
            self.token = "token"

    credentials = RefreshingCredentials()
    store = GcsObjectStore(client=SimpleNamespace(_credentials=None))
    monkeypatch.setattr(
        object_store_module.google.auth,
        "default",
        lambda scopes: (credentials, "project"),
    )

    assert store._get_signed_url_credentials(store._get_client()) is credentials
    assert store._get_signed_url_credentials(store._get_client()) is credentials
    assert store._get_signed_url_auth_kwargs(store._get_client()) == {
        "service_account_email": "svc@example.test",
        "access_token": "token",
    }
    assert credentials.refreshed is True

    class ScopeCredentials:
        def with_scopes(self, scopes: object) -> object:
            return SimpleNamespace(scopes=scopes)

    scoped_store = GcsObjectStore(
        client=SimpleNamespace(_credentials=ScopeCredentials())
    )
    scoped = scoped_store._get_signed_url_credentials(scoped_store._get_client())
    assert scoped.scopes == object_store_module.SIGNED_URL_SIGNING_SCOPES

    fallback_credentials = SimpleNamespace(
        valid=True,
        service_account_email="svc2@example.test",
        token="token2",
    )
    monkeypatch.setattr(
        object_store_module.google.auth,
        "default",
        lambda scopes: (fallback_credentials, "project"),
    )
    fallback_store = GcsObjectStore(client=SimpleNamespace(_credentials=object()))
    assert (
        fallback_store._get_signed_url_credentials(fallback_store._get_client())
        is fallback_credentials
    )

    class BadCredentials:
        valid = True
        service_account_email = None
        token = None

        def refresh(self, request: object) -> None:
            return None

    bad_store = GcsObjectStore(client=SimpleNamespace(_credentials=None))
    bad_store._signed_url_credentials = BadCredentials()
    with pytest.raises(RuntimeError, match="service account email"):
        bad_store._get_signed_url_auth_kwargs(bad_store._get_client())

    assert issubclass(GcsObjectStore._get_not_found_error(), Exception)
