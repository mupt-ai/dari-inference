import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError
from pydantic_settings import PydanticBaseSettingsSource

from app import settings as settings_module
from app.settings import BillingTasksRuntimeConfig, Settings, get_settings
from tests.helpers import build_settings, build_test_client


class ProductionValidationSettings(Settings):
    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[Settings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        del settings_cls, env_settings, dotenv_settings, file_secret_settings
        return (init_settings,)


def _set_minimal_runtime_env(monkeypatch) -> None:
    monkeypatch.setenv("CREDENTIALS_CIPHER_BACKEND", "insecure")
    monkeypatch.setenv("OBJECT_STORE_BACKEND", "memory")


def test_settings_default_to_safe_values() -> None:
    settings = build_settings(
        docs_enabled=None,
        openapi_enabled=None,
    )

    assert settings.docs_enabled is False
    assert settings.openapi_enabled is False


def test_settings_default_reload_is_disabled() -> None:
    assert build_settings().reload is False


def test_settings_expose_production_policy_environment() -> None:
    assert build_settings(dari_env="local").is_prod is False
    assert build_settings(dari_env="dev").is_prod is False
    assert _prod_safe_settings().is_prod is True

    with pytest.raises(ValidationError):
        build_settings(dari_env="production")


def _prod_safe_settings(**overrides) -> Settings:
    settings = {
        "dari_env": "prod",
        "allow_test_api_keys": False,
        "credentials_cipher_backend": "kms",
        "credentials_kms_key_name": "projects/test/locations/global/keyRings/r/cryptoKeys/k",
        "object_store_backend": "gcs",
        "database_backend": "postgres",
    }
    settings.update(overrides)
    return ProductionValidationSettings(**settings)


def test_settings_reject_unsafe_production_modes() -> None:
    cases = [
        ({"allow_test_api_keys": True}, "ALLOW_TEST_API_KEYS"),
        ({"credentials_cipher_backend": "insecure"}, "CREDENTIALS_CIPHER_BACKEND"),
        ({"object_store_backend": "memory"}, "OBJECT_STORE_BACKEND"),
        ({"object_store_backend": "filesystem"}, "OBJECT_STORE_BACKEND"),
        ({"database_backend": "sqlite_memory"}, "DATABASE_BACKEND"),
    ]
    for overrides, match in cases:
        with pytest.raises(ValidationError, match=match):
            _prod_safe_settings(**overrides)


def test_settings_support_comma_separated_cors_env(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv(
        "CORS_ALLOW_ORIGINS",
        "https://app.example.com,https://admin.example.com",
    )

    settings = Settings()

    assert settings.cors_allow_origins == [
        "https://app.example.com",
        "https://admin.example.com",
    ]


def test_settings_support_json_array_cors_env(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv(
        "CORS_ALLOW_ORIGINS",
        '["https://app.example.com","https://admin.example.com"]',
    )

    settings = Settings()

    assert settings.cors_allow_origins == [
        "https://app.example.com",
        "https://admin.example.com",
    ]


def test_settings_normalize_log_level() -> None:
    settings = Settings(
        log_level="debug",
        credentials_cipher_backend="insecure",
        object_store_backend="memory",
    )

    assert settings.log_level == "DEBUG"


def test_settings_normalize_public_api_base_url() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        public_api_base_url="https://api.example.com/",
        object_store_backend="memory",
    )

    assert settings.public_api_base_url == "https://api.example.com"


def test_settings_normalize_supabase_url() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        supabase_url="https://project.supabase.co/",
        supabase_publishable_key="sb_publishable_test",
        object_store_backend="memory",
    )

    assert settings.supabase_url == "https://project.supabase.co"
    assert settings.supabase_auth_url == "https://project.supabase.co/auth/v1"
    assert (
        settings.supabase_openid_configuration_url
        == "https://project.supabase.co/auth/v1/.well-known/openid-configuration"
    )
    assert not settings.resend_invitation_email_configured


def test_settings_enable_resend_invitation_email_with_api_key() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        resend_api_key="re_test",
        web_app_url="https://app.example.com",
        object_store_backend="memory",
    )

    assert settings.resend_invitation_email_configured
    assert settings.invitation_email_from == "Dari <noreply@dari.dev>"


def test_settings_reject_unsupported_log_level() -> None:
    with pytest.raises(ValidationError):
        Settings(
            log_level="TRACE",
            credentials_cipher_backend="insecure",
            object_store_backend="memory",
        )


def test_settings_reject_public_api_base_url_with_path() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            public_api_base_url="https://api.example.com/v1",
            object_store_backend="memory",
        )


def test_settings_reject_partial_supabase_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            supabase_url="https://project.supabase.co",
            object_store_backend="memory",
        )


def test_settings_allow_empty_supabase_env_values(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", " ")
    monkeypatch.setenv("RESEND_API_KEY", " ")

    settings = Settings()

    assert settings.supabase_url is None
    assert settings.supabase_publishable_key is None
    assert settings.resend_api_key is None


def test_settings_reject_resend_api_key_without_web_app_url() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            resend_api_key="re_test",
            object_store_backend="memory",
        )


def test_settings_allow_empty_stripe_env_values(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", " ")
    monkeypatch.setenv("STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID", " ")

    settings = Settings()

    assert settings.stripe_secret_key is None
    assert settings.stripe_webhook_secret is None
    assert settings.stripe_monthly_subscription_price_id is None


def test_settings_read_billing_policy_version(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)

    assert Settings().billing_policy_version == "legacy"

    monkeypatch.setenv("DARI_BILLING_POLICY_VERSION", "savings_v1")
    with pytest.raises(ValidationError, match="required when the billing policy"):
        Settings()
    for name, value in (
        ("GOOGLE_CLOUD_PROJECT", "dari-test"),
        ("BILLING_TASKS_LOCATION", "us-central1"),
        ("METRONOME_DELIVERY_TASK_QUEUE", "dari-metronome-deliver-test"),
        (
            "BILLING_TASK_OIDC_SERVICE_ACCOUNT_EMAIL",
            "dari-billing-tasks@dari-test.iam.gserviceaccount.com",
        ),
        ("PUBLIC_API_BASE_URL", "https://api.test.dari.dev"),
    ):
        monkeypatch.setenv(name, value)
    assert Settings().billing_policy_version == "savings_v1"

    monkeypatch.setenv("DARI_BILLING_POLICY_VERSION", "active")
    with pytest.raises(ValidationError):
        Settings()


def _task_settings(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "google_cloud_project": "dari-test",
        "billing_tasks_location": "us-central1",
        "metronome_delivery_task_queue": "dari-metronome-deliver-test",
        "billing_task_oidc_service_account_email": (
            "dari-billing-tasks@dari-test.iam.gserviceaccount.com"
        ),
        "public_api_base_url": "https://api.test.dari.dev",
    }
    values.update(overrides)
    return values


def test_settings_accept_complete_billing_task_configuration() -> None:
    settings = build_settings(**_task_settings())

    assert settings.billing_tasks_runtime_config == BillingTasksRuntimeConfig(
        project_id="dari-test",
        location="us-central1",
        delivery_queue="dari-metronome-deliver-test",
        oidc_service_account_email=(
            "dari-billing-tasks@dari-test.iam.gserviceaccount.com"
        ),
        public_api_base_url="https://api.test.dari.dev",
    )
    assert build_settings().billing_tasks_runtime_config is None


def test_settings_reject_partial_or_unsafe_billing_task_configuration() -> None:
    with pytest.raises(
        ValidationError,
        match="Billing task configuration is incomplete.*BILLING_TASKS_LOCATION",
    ):
        build_settings(google_cloud_project="dari-test")

    with pytest.raises(ValidationError, match="must use HTTPS"):
        build_settings(**_task_settings(public_api_base_url="http://api.test.dari.dev"))

    with pytest.raises(ValidationError, match="Google service account"):
        build_settings(
            **_task_settings(billing_task_oidc_service_account_email="ops@dari.dev")
        )


def test_non_legacy_policy_requires_billing_task_configuration() -> None:
    with pytest.raises(ValidationError, match="required when the billing policy"):
        build_settings(billing_policy_version="savings_v1")

    settings = build_settings(billing_policy_version="savings_v1", **_task_settings())
    assert settings.billing_tasks_runtime_config is not None


def test_build_settings_is_hermetic_against_ambient_environment(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "9090")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("REQUEST_ID_HEADER", "X-Leaky-Header")
    monkeypatch.setenv(
        "CORS_ALLOW_ORIGINS",
        "https://app.example.com,https://admin.example.com",
    )

    settings = build_settings()

    assert settings.host == "0.0.0.0"
    assert settings.port == 8080
    assert settings.log_level == "INFO"
    assert settings.request_id_header == "X-Request-Id"
    assert settings.cors_allow_origins == []


def test_settings_require_explicit_object_store_backend() -> None:
    with pytest.raises(
        ValidationError,
        match="OBJECT_STORE_BACKEND is required.",
    ):
        Settings(credentials_cipher_backend="insecure")


def test_helpers_import_cleanly_with_cors_env_configured() -> None:
    service_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", "import tests.helpers; print('ok')"],
        cwd=service_root,
        env={
            **os.environ,
            "CORS_ALLOW_ORIGINS": ("https://app.example.com,https://admin.example.com"),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_public_api_prefix_is_fixed_to_v1(monkeypatch) -> None:
    monkeypatch.setenv("API_PREFIX", "/v2")

    settings = build_settings(docs_enabled=True, openapi_enabled=True)

    assert not hasattr(settings, "api_prefix")

    with build_test_client(docs_enabled=True, openapi_enabled=True) as client:
        v1_openapi_response = client.get("/v1/openapi.json")
        v2_openapi_response = client.get("/v2/openapi.json")

    assert v1_openapi_response.status_code == 200
    assert v2_openapi_response.status_code == 404


def test_docs_and_openapi_are_disabled_when_configured() -> None:
    with build_test_client() as client:
        docs_response = client.get("/docs")
        openapi_response = client.get("/v1/openapi.json")

    assert docs_response.status_code == 404
    assert openapi_response.status_code == 404


def test_docs_and_openapi_can_be_enabled_for_local_dev() -> None:
    with build_test_client(docs_enabled=True, openapi_enabled=True) as client:
        docs_response = client.get("/docs")
        openapi_response = client.get("/v1/openapi.json")

    assert docs_response.status_code == 200
    assert "text/html" in docs_response.headers["content-type"]
    assert openapi_response.status_code == 200
    assert openapi_response.json()["info"]["title"] == "Dari API"


def test_cors_middleware_uses_configured_origins() -> None:
    with build_test_client(
        cors_allow_origins=["https://app.example.com"],
    ) as client:
        response = client.get(
            "/healthz",
            headers={"Origin": "https://app.example.com"},
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "X-Request-Id" in response.headers["access-control-expose-headers"]
    assert "access-control-allow-credentials" not in response.headers


def test_settings_cover_validator_error_edges(monkeypatch) -> None:
    base = {
        "credentials_cipher_backend": "insecure",
        "object_store_backend": "memory",
    }

    monkeypatch.setattr(settings_module.json, "loads", lambda _value: {"origin": "x"})
    with pytest.raises(ValueError, match="JSON value must be a list"):
        Settings.parse_cors_allow_origins('["https://app.example.com"]')

    for overrides in (
        {"log_level": 20},
        {"public_api_base_url": 123},
        {"supabase_url": 123, "supabase_publishable_key": "sb_test"},
        {"supabase_url": "https://supabase.test", "supabase_publishable_key": 123},
        {"stripe_secret_key": 123},
    ):
        with pytest.raises(ValidationError):
            Settings(**base, **overrides)

    with pytest.raises(ValidationError, match="CREDENTIALS_KMS_KEY_NAME"):
        Settings(
            **(
                base
                | {
                    "credentials_cipher_backend": "kms",
                    "credentials_kms_key_name": None,
                }
            )
        )

    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        Settings(**base).supabase_auth_url

    get_settings.cache_clear()
    monkeypatch.setenv("CREDENTIALS_CIPHER_BACKEND", "insecure")
    monkeypatch.setenv("OBJECT_STORE_BACKEND", "memory")
    try:
        assert isinstance(get_settings(), Settings)
    finally:
        get_settings.cache_clear()
