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


def test_azure_credential_body_normalizes_the_resource_endpoint() -> None:
    payload = CreateProviderCredentialPayload.model_validate(
        {
            "label": "Azure Production",
            "provider": "azure",
            "auth": {
                "type": "azure_api_key",
                "api_key": "azure-key",
                "endpoint": " https://dari.services.ai.azure.com/ ",
            },
        }
    )
    assert payload.auth.type == "azure_api_key"
    assert payload.auth.endpoint == "https://dari.services.ai.azure.com"

    for endpoint in (
        "https://dari.services.ai.azure.com/openai/v1",
        "http://dari.services.ai.azure.com",
        "dari.services.ai.azure.com",
    ):
        with pytest.raises(ValidationError, match="endpoint"):
            CreateProviderCredentialPayload.model_validate(
                {
                    "label": "Azure Production",
                    "provider": "azure",
                    "auth": {
                        "type": "azure_api_key",
                        "api_key": "azure-key",
                        "endpoint": endpoint,
                    },
                }
            )


def test_azure_credential_update_allows_endpoint_only_change() -> None:
    payload = UpdateProviderCredentialPayload.model_validate(
        {
            "label": "Azure Production",
            "endpoint": "https://dari-eu.openai.azure.com/",
        }
    )
    assert payload.auth is None
    assert payload.endpoint == "https://dari-eu.openai.azure.com"

    with pytest.raises(
        ValidationError, match="region cannot be combined with endpoint"
    ):
        UpdateProviderCredentialPayload.model_validate(
            {
                "label": "Azure Production",
                "region": "us-east-1",
                "endpoint": "https://dari-eu.openai.azure.com",
            }
        )
    with pytest.raises(ValidationError, match="cannot be combined with auth"):
        UpdateProviderCredentialPayload.model_validate(
            {
                "label": "Azure Production",
                "endpoint": "https://dari-eu.openai.azure.com",
                "auth": {"type": "api_key", "api_key": "sk-test"},
            }
        )
