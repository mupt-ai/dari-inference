from __future__ import annotations

from collections.abc import AsyncIterator
from io import BytesIO
from typing import BinaryIO

from fastapi import HTTPException
import pytest

from app.routes import dev as dev_routes


class _FakeRequest:
    def __init__(
        self, chunks: list[bytes], *, content_length: str | None = None
    ) -> None:
        self._chunks = chunks
        self.headers = {}
        if content_length is not None:
            self.headers["content-length"] = content_length

    async def stream(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


class _FileUploadStore:
    def __init__(self, *, expected_size: int = 4, exc: Exception | None = None) -> None:
        self.expected_size = expected_size
        self.exc = exc
        self.calls: list[tuple[str, bytes, int]] = []

    def upload_token_size_bytes(self, token: str) -> int:
        assert token == "token_123"
        return self.expected_size

    async def accept_upload_token(self, token: str, payload: bytes) -> None:
        del token, payload

    async def accept_upload_token_file(
        self,
        token: str,
        upload: BinaryIO,
        *,
        size_bytes: int,
    ) -> None:
        payload = upload.read()
        self.calls.append((token, payload, size_bytes))
        if self.exc is not None:
            raise self.exc


class _BytesUploadStore:
    def __init__(self) -> None:
        self.payload: bytes | None = None

    def upload_token_size_bytes(self, token: str) -> int:
        assert token == "token_123"
        return 4

    async def accept_upload_token(self, token: str, payload: bytes) -> None:
        assert token == "token_123"
        self.payload = payload


@pytest.mark.asyncio
async def test_dev_object_upload_success_and_error_translation() -> None:
    store = _FileUploadStore()
    response = await dev_routes.dev_object_upload(
        "token_123",
        _FakeRequest([b"ab", b"cd"], content_length="4"),
        object_store=store,
    )
    assert response.status_code == 200
    assert store.calls == [("token_123", b"abcd", 4)]

    with pytest.raises(HTTPException) as disabled:
        await dev_routes.dev_object_upload(
            "token_123",
            _FakeRequest([b"abcd"]),
            object_store=object(),
        )
    assert disabled.value.status_code == 404

    for exc, status_code in (
        (KeyError("missing"), 404),
        (FileExistsError("dupe"), 409),
        (ValueError("bad size"), 400),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await dev_routes.dev_object_upload(
                "token_123",
                _FakeRequest([b"abcd"]),
                object_store=_FileUploadStore(exc=exc),
            )
        assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_receive_local_upload_size_guards_and_fallback_commit() -> None:
    with pytest.raises(HTTPException) as declared_too_large:
        await dev_routes._receive_local_upload(
            _FileUploadStore(expected_size=4),
            "token_123",
            _FakeRequest([b"abcd"], content_length="5"),
        )
    assert declared_too_large.value.status_code == 413

    with pytest.raises(HTTPException) as streamed_too_large:
        await dev_routes._copy_request_body(
            _FakeRequest([b"abc", b"de"]),
            BytesIO(),
            expected_size=4,
        )
    assert streamed_too_large.value.status_code == 413

    with pytest.raises(HTTPException) as size_mismatch:
        await dev_routes._receive_local_upload(
            _FileUploadStore(expected_size=4),
            "token_123",
            _FakeRequest([b"abc"]),
        )
    assert size_mismatch.value.status_code == 400

    fallback = _BytesUploadStore()
    upload = BytesIO(b"abcd")
    await dev_routes._commit_local_upload(
        fallback,
        "token_123",
        upload,
        size_bytes=4,
    )
    assert fallback.payload == b"abcd"


@pytest.mark.parametrize("content_length", ["not-an-int", "-1"])
def test_declared_content_length_validation(content_length: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        dev_routes._declared_content_length(
            _FakeRequest([], content_length=content_length),
        )
    assert exc_info.value.status_code == 400


def test_declared_content_length_optional() -> None:
    assert dev_routes._declared_content_length(_FakeRequest([])) is None
