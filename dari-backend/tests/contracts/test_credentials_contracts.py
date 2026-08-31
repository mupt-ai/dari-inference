import pytest
from pydantic import ValidationError

from agent_host.contracts import UpdateProviderCredentialPayload


def test_aws_credential_update_allows_region_only_change() -> None:
    payload = UpdateProviderCredentialPayload.model_validate(
        {
            "label": "Bedrock Production",
            "region": "us-west-2",
        }
    )

    assert payload.auth is None
    assert payload.region == "us-west-2"


def test_aws_credential_update_rejects_partial_secret_replacement() -> None:
    with pytest.raises(
        ValidationError,
        match="secret_access_key",
    ):
        UpdateProviderCredentialPayload.model_validate(
            {
                "label": "Bedrock Production",
                "auth": {
                    "type": "aws_sigv4",
                    "access_key_id": "AKIAEXAMPLE",
                    "region": "us-west-2",
                },
            }
        )
