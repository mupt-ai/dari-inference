"""Credential ciphers used by runtime services."""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict

from google.cloud import kms

_DECRYPT_CACHE_MAX_ENTRIES = 1024


class InsecureTestCredentialCipher:
    """Deterministic non-KMS cipher used only in test environments."""

    def __init__(self, key_name: str = "test-kms://local") -> None:
        self._key_name = key_name

    @property
    def key_name(self) -> str:
        return self._key_name

    async def encrypt(self, plaintext: str) -> str:
        return base64.b64encode(plaintext.encode("utf-8")).decode("ascii")

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str:
        del key_name
        return base64.b64decode(ciphertext.encode("ascii")).decode("utf-8")


class GoogleKmsCredentialCipher:
    """Cloud KMS-backed credential encryption for runtime services."""

    def __init__(
        self,
        key_name: str,
        *,
        client: kms.KeyManagementServiceClient,
    ) -> None:
        self._key_name = key_name
        self._client = client
        self._decrypt_cache: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._decrypt_in_flight: dict[tuple[str, str], asyncio.Task[str]] = {}
        self._decrypt_cache_lock = asyncio.Lock()

    @property
    def key_name(self) -> str:
        return self._key_name

    async def encrypt(self, plaintext: str) -> str:
        return await asyncio.to_thread(self._encrypt_blocking, plaintext)

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str:
        cache_key = (key_name, ciphertext)
        async with self._decrypt_cache_lock:
            cached = self._decrypt_cache.get(cache_key)
            if cached is not None:
                self._decrypt_cache.move_to_end(cache_key)
                return cached
            pending = self._decrypt_in_flight.get(cache_key)
            if pending is None:
                pending = asyncio.create_task(
                    asyncio.to_thread(self._decrypt_blocking, ciphertext, key_name),
                    name="kms_credential_decrypt",
                )
                self._decrypt_in_flight[cache_key] = pending
                pending.add_done_callback(
                    lambda task: self._cache_decrypt_result(cache_key, task)
                )
        return await asyncio.shield(pending)

    def _cache_decrypt_result(
        self,
        cache_key: tuple[str, str],
        task: asyncio.Task[str],
    ) -> None:
        if self._decrypt_in_flight.get(cache_key) is not task:
            return
        self._decrypt_in_flight.pop(cache_key)
        if task.cancelled():
            return
        try:
            plaintext = task.result()
        except Exception:
            return
        self._decrypt_cache[cache_key] = plaintext
        self._decrypt_cache.move_to_end(cache_key)
        while len(self._decrypt_cache) > _DECRYPT_CACHE_MAX_ENTRIES:
            self._decrypt_cache.popitem(last=False)

    def _encrypt_blocking(self, plaintext: str) -> str:
        response = self._client.encrypt(
            request={
                "name": self._key_name,
                "plaintext": plaintext.encode("utf-8"),
            }
        )
        return base64.b64encode(bytes(response.ciphertext)).decode("ascii")

    def _decrypt_blocking(self, ciphertext: str, key_name: str) -> str:
        response = self._client.decrypt(
            request={
                "name": key_name,
                "ciphertext": base64.b64decode(ciphertext.encode("ascii")),
            }
        )
        return bytes(response.plaintext).decode("utf-8")
