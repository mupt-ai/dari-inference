from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest

from agent_host.execution import GoogleKmsCredentialCipher


class _RecordingKmsClient:
    def __init__(self) -> None:
        self.decrypt_calls: list[dict[str, object]] = []

    def decrypt(self, *, request: dict[str, object]) -> SimpleNamespace:
        self.decrypt_calls.append(request)
        return SimpleNamespace(
            plaintext=f"plaintext:{request['name']}".encode(),
        )


@pytest.mark.asyncio
async def test_kms_decrypt_caches_plaintext_and_coalesces_concurrent_misses() -> None:
    client = _RecordingKmsClient()
    cipher = GoogleKmsCredentialCipher("kms/current", client=client)
    ciphertext = base64.b64encode(b"ciphertext").decode()

    plaintexts = await asyncio.gather(
        *(cipher.decrypt(ciphertext, key_name="kms/original") for _index in range(10))
    )
    cached = await cipher.decrypt(ciphertext, key_name="kms/original")
    other_key = await cipher.decrypt(ciphertext, key_name="kms/rotated")

    assert plaintexts == ["plaintext:kms/original"] * 10
    assert cached == "plaintext:kms/original"
    assert other_key == "plaintext:kms/rotated"
    assert len(client.decrypt_calls) == 2
