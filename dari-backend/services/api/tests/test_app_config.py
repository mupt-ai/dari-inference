import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError
from pydantic_settings import PydanticBaseSettingsSource

from agent_host.contracts import (
    DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
)
from app import settings as settings_module
from app.settings import Settings, get_settings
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
    monkeypatch.setenv("RUNTIME_IMAGE_BUILDER_BACKEND", "memory")
    monkeypatch.setenv("CREDENTIALS_CIPHER_BACKEND", "insecure")
    monkeypatch.setenv("SOURCE_SNAPSHOT_STORE_BACKEND", "memory")


def test_settings_default_to_safe_values() -> None:
    settings = build_settings(
        docs_enabled=None,
        openapi_enabled=None,
    )

    assert settings.docs_enabled is False
    assert settings.openapi_enabled is False


def test_settings_default_reload_is_disabled() -> None:
    assert build_settings().reload is False


def test_settings_use_shared_timeout_defaults() -> None:
    settings = build_settings()

    assert settings.session_idle_timeout_seconds == DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
    assert settings.sandbox_timeout_seconds == DEFAULT_SANDBOX_TIMEOUT_SECONDS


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
        "source_snapshot_store_backend": "gcs",
        "source_snapshot_bucket": "prod-snapshots",
        "database_backend": "postgres",
        "temporal_client_backend": "temporal",
        "temporal_address": "temporal.example:7233",
        "temporal_namespace": "prod",
        "session_sandbox_backend": "e2b",
        "prepared_runtime_builder_backend": "e2b",
    }
    settings.update(overrides)
    return ProductionValidationSettings(**settings)


def test_settings_reject_unsafe_production_modes() -> None:
    cases = [
        ({"allow_test_api_keys": True}, "ALLOW_TEST_API_KEYS"),
        ({"auto_approve_new_users": True}, "DARI_AUTO_APPROVE_NEW_USERS"),
        ({"credentials_cipher_backend": "insecure"}, "CREDENTIALS_CIPHER_BACKEND"),
        ({"source_snapshot_store_backend": "memory"}, "SOURCE_SNAPSHOT_STORE_BACKEND"),
        (
            {"source_snapshot_store_backend": "filesystem"},
            "SOURCE_SNAPSHOT_STORE_BACKEND",
        ),
        ({"temporal_client_backend": "disabled"}, "TEMPORAL_CLIENT_BACKEND"),
        ({"database_backend": "sqlite_memory"}, "DATABASE_BACKEND"),
        ({"session_sandbox_backend": "local"}, "SESSION_SANDBOX_BACKEND"),
        (
            {"prepared_runtime_builder_backend": "memory"},
            "PREPARED_RUNTIME_BUILDER_BACKEND",
        ),
    ]
    for overrides, match in cases:
        with pytest.raises(ValidationError, match=match):
            _prod_safe_settings(**overrides)


def test_settings_support_comma_separated_cors_env(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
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
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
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
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        source_snapshot_store_backend="memory",
    )

    assert settings.log_level == "DEBUG"


def test_settings_normalize_public_api_base_url() -> None:
    settings = Settings(
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        public_api_base_url="https://api.example.com/",
        source_snapshot_store_backend="memory",
    )

    assert settings.public_api_base_url == "https://api.example.com"


def test_settings_normalize_supabase_url() -> None:
    settings = Settings(
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        supabase_url="https://project.supabase.co/",
        supabase_publishable_key="sb_publishable_test",
        source_snapshot_store_backend="memory",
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
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        resend_api_key="re_test",
        web_app_url="https://app.example.com",
        source_snapshot_store_backend="memory",
    )

    assert settings.resend_invitation_email_configured
    assert settings.invitation_email_from == "Dari <noreply@dari.dev>"


def test_settings_reject_unsupported_log_level() -> None:
    with pytest.raises(ValidationError):
        Settings(
            log_level="TRACE",
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
            source_snapshot_store_backend="memory",
        )


def test_settings_reject_public_api_base_url_with_path() -> None:
    with pytest.raises(ValidationError):
        Settings(
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
            public_api_base_url="https://api.example.com/v1",
            source_snapshot_store_backend="memory",
        )


def test_settings_reject_partial_supabase_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
            supabase_url="https://project.supabase.co",
            source_snapshot_store_backend="memory",
        )


def test_settings_allow_empty_supabase_env_values(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", " ")
    monkeypatch.setenv("RESEND_API_KEY", " ")
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")

    settings = Settings()

    assert settings.supabase_url is None
    assert settings.supabase_publishable_key is None
    assert settings.resend_api_key is None


def test_settings_reject_resend_api_key_without_web_app_url() -> None:
    with pytest.raises(ValidationError):
        Settings(
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
            resend_api_key="re_test",
            source_snapshot_store_backend="memory",
        )


def test_settings_allow_empty_stripe_env_values(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", " ")
    monkeypatch.setenv("STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID", " ")
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")

    settings = Settings()

    assert settings.stripe_secret_key is None
    assert settings.stripe_webhook_secret is None
    assert settings.stripe_monthly_subscription_price_id is None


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


def test_settings_default_temporal_task_queue_is_generic() -> None:
    settings = Settings(
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        source_snapshot_store_backend="memory",
    )

    assert settings.temporal_task_queue == "dari-sessions"


def test_settings_allow_temporal_to_be_unconfigured() -> None:
    settings = Settings(
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        source_snapshot_store_backend="memory",
    )

    assert settings.temporal_configured is False
    assert settings.temporal_client_backend == "disabled"
    assert settings.temporal_address is None
    assert settings.temporal_namespace is None


def test_settings_reject_partial_temporal_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
            temporal_address="temporal.example:7233",
            source_snapshot_store_backend="memory",
        )


def test_settings_require_explicit_source_store_without_bucket() -> None:
    with pytest.raises(
        ValidationError,
        match=(
            "SOURCE_SNAPSHOT_STORE_BACKEND is required unless "
            "SOURCE_SNAPSHOT_BUCKET is set."
        ),
    ):
        Settings(
            runtime_image_builder_backend="memory",
            credentials_cipher_backend="insecure",
        )


def test_settings_support_legacy_gcs_bucket_env(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
    monkeypatch.setenv("GCS_BUCKET", "legacy-source-bucket")

    settings = Settings()

    assert settings.source_snapshot_bucket == "legacy-source-bucket"


def test_settings_use_canonical_file_env_names_only(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
    monkeypatch.setenv("FILE_BUCKET", "canonical-file-bucket")
    monkeypatch.setenv("FILE_UPLOAD_MAX_SIZE_BYTES", "1234")

    settings = Settings()

    assert settings.file_bucket == "canonical-file-bucket"
    assert settings.file_upload_max_size_bytes == 1234


def test_settings_ignore_undocumented_legacy_file_env_aliases(monkeypatch) -> None:
    _set_minimal_runtime_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
    monkeypatch.setenv("DARI_FILE_BUCKET", "legacy-file-bucket")
    monkeypatch.setenv("DARI_FILE_UPLOAD_MAX_SIZE_BYTES", "4321")

    settings = Settings()

    assert settings.file_bucket == settings.source_snapshot_bucket
    assert settings.file_upload_max_size_bytes == 50 * 1024 * 1024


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
        "runtime_image_builder_backend": "memory",
        "credentials_cipher_backend": "insecure",
        "source_snapshot_store_backend": "memory",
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

    settings = Settings(
        runtime_image_builder_backend="memory",
        credentials_cipher_backend="insecure",
        source_snapshot_bucket="snapshots",
    )
    assert settings.source_snapshot_store_backend == "gcs"
    assert settings.file_bucket == "snapshots"

    for overrides, match in (
        (
            {
                "source_snapshot_store_backend": "filesystem",
                "source_snapshot_bucket": None,
            },
            "SOURCE_SNAPSHOT_BUCKET",
        ),
        ({"file_upload_max_size_bytes": 0}, "FILE_UPLOAD_MAX_SIZE_BYTES"),
        ({"source_snapshot_max_size_bytes": 0}, "SOURCE_SNAPSHOT_MAX_SIZE_BYTES"),
        (
            {"session_workflow_continue_as_new_after_messages": 0},
            "CONTINUE_AS_NEW",
        ),
        (
            {"session_workflow_run_timeout_seconds": 1},
            "run_timeout_seconds",
        ),
        (
            {
                "temporal_client_backend": "temporal",
                "temporal_address": None,
                "temporal_namespace": None,
            },
            "TEMPORAL_ADDRESS",
        ),
        (
            {"credentials_cipher_backend": "kms", "credentials_kms_key_name": None},
            "CREDENTIALS_KMS_KEY_NAME",
        ),
    ):
        with pytest.raises(ValidationError, match=match):
            Settings(**(base | overrides))

    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        Settings(**base).supabase_auth_url

    get_settings.cache_clear()
    monkeypatch.setenv("RUNTIME_IMAGE_BUILDER_BACKEND", "memory")
    monkeypatch.setenv("CREDENTIALS_CIPHER_BACKEND", "insecure")
    monkeypatch.setenv("SOURCE_SNAPSHOT_STORE_BACKEND", "memory")
    try:
        assert isinstance(get_settings(), Settings)
    finally:
        get_settings.cache_clear()
