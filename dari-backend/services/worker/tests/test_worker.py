from __future__ import annotations

from google.cloud import kms

from app import bootstrap
from app.bootstrap import build_credential_cipher
from app.settings import Settings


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
