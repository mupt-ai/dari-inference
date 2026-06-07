"""Single-use upload token bookkeeping for local object stores."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class UploadTarget:
    """Reserved object-store target for a signed upload token."""

    bucket: str
    object_key: str
    size_bytes: int


class UploadTokenRegistry:
    """In-process registry for local development upload tokens."""

    def __init__(self) -> None:
        self._targets: dict[str, UploadTarget] = {}

    def reserve(self, *, bucket: str, object_key: str, size_bytes: int) -> str:
        token = uuid4().hex
        self._targets[token] = UploadTarget(bucket, object_key, size_bytes)
        return token

    def size_bytes(self, token: str) -> int:
        return self._get(token).size_bytes

    def pop(self, token: str, *, actual_size_bytes: int) -> UploadTarget:
        target = self._get(token)
        del self._targets[token]
        if actual_size_bytes != target.size_bytes:
            raise ValueError(
                "Uploaded archive size did not match the reserved snapshot size."
            )
        return target

    def _get(self, token: str) -> UploadTarget:
        if not token:
            raise KeyError(f"Unknown upload token {token!r}.")
        try:
            return self._targets[token]
        except KeyError as exc:
            raise KeyError(f"Unknown upload token {token!r}.") from exc
