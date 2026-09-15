import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    CreateProviderCredentialPayload,
    UpdateProviderCredentialPayload,
)


def test_aws_credential_update_allows_region_only_change() -> None:
    payload = UpdateProviderCredentialPayload.model_validate(
        {
            "label": "Bedrock Production",
            "region": "us-west-2",
        }
    )

    assert payload.auth is None
    assert payload.region == "us-west-2"


def test_aws_assume_role_credential_requires_an_iam_role_arn() -> None:
    payload = CreateProviderCredentialPayload.model_validate(
        {
            "label": "Bedrock Role",
            "provider": "amazon-bedrock",
            "auth": {
                "type": "aws_assume_role",
                "role_arn": "arn:aws:iam::123456789012:role/service/dari-bedrock",
                "region": "us-east-1",
            },
        }
    )
    assert payload.auth.type == "aws_assume_role"

    with pytest.raises(ValidationError, match="role_arn"):
        CreateProviderCredentialPayload.model_validate(
            {
                "label": "Bedrock Role",
                "provider": "amazon-bedrock",
                "auth": {
                    "type": "aws_assume_role",
                    "role_arn": "arn:aws:iam::123456789012:user/not-a-role",
                    "region": "us-east-1",
                },
            }
        )
    with pytest.raises(ValidationError, match="external_id"):
        CreateProviderCredentialPayload.model_validate(
            {
                "label": "Bedrock Role",
                "provider": "amazon-bedrock",
                "auth": {
                    "type": "aws_assume_role",
                    "role_arn": "arn:aws:iam::123456789012:role/dari-bedrock",
                    "external_id": "chosen-by-customer",
                    "region": "us-east-1",
                },
            }
        )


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
