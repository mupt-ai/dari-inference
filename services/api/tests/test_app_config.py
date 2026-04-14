import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.settings import Settings
from tests.helpers import build_settings, build_test_client


def _set_runtime_image_env(monkeypatch) -> None:
    monkeypatch.setenv(
        "RUNTIME_IMAGE_REPOSITORY_URL",
        "us-central1-docker.pkg.dev/test-project/agent-host",
    )
    monkeypatch.setenv(
        "RUNTIME_IMAGE_BUILD_SERVICE_ACCOUNT_EMAIL",
        "test-builder@test-project.iam.gserviceaccount.com",
    )
    monkeypatch.setenv(
        "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON",
        '{"type":"service_account","client_email":"test-puller@test-project.iam.gserviceaccount.com","private_key":"placeholder"}',
    )


def test_settings_default_to_prod_safe_values() -> None:
    settings = build_settings(
        app_env="prod",
        docs_enabled=None,
        openapi_enabled=None,
    )

    assert settings.app_env == "prod"
    assert settings.docs_enabled is False
    assert settings.openapi_enabled is False


def test_dev_environment_opt_in_enables_docs_and_openapi_by_default() -> None:
    settings = build_settings(
        app_env="dev",
        docs_enabled=None,
        openapi_enabled=None,
    )

    assert settings.docs_enabled is True
    assert settings.openapi_enabled is True


def test_settings_support_comma_separated_cors_env(monkeypatch) -> None:
    _set_runtime_image_env(monkeypatch)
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
    _set_runtime_image_env(monkeypatch)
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
        app_env="test",
        docs_enabled=False,
        openapi_enabled=False,
        log_level="debug",
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
    )

    assert settings.log_level == "DEBUG"


def test_settings_normalize_public_api_base_url() -> None:
    settings = Settings(
        app_env="test",
        docs_enabled=False,
        openapi_enabled=False,
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
        public_api_base_url="https://api.example.com/",
    )

    assert settings.public_api_base_url == "https://api.example.com"


def test_settings_normalize_supabase_url() -> None:
    settings = Settings(
        app_env="test",
        docs_enabled=False,
        openapi_enabled=False,
        supabase_url="https://project.supabase.co/",
        supabase_publishable_key="sb_publishable_test",
    )

    assert settings.supabase_url == "https://project.supabase.co"
    assert settings.supabase_auth_url == "https://project.supabase.co/auth/v1"


def test_settings_reject_unsupported_log_level() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="test",
            docs_enabled=False,
            openapi_enabled=False,
            log_level="TRACE",
            temporal_address="temporal.example:7233",
            temporal_namespace="agents",
        )


def test_settings_reject_public_api_base_url_with_path() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="test",
            docs_enabled=False,
            openapi_enabled=False,
            temporal_address="temporal.example:7233",
            temporal_namespace="agents",
            public_api_base_url="https://api.example.com/v1",
        )


def test_settings_reject_partial_supabase_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="test",
            docs_enabled=False,
            openapi_enabled=False,
            supabase_url="https://project.supabase.co",
        )


def test_settings_allow_empty_supabase_env_values(monkeypatch) -> None:
    _set_runtime_image_env(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", " ")
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")

    settings = Settings()

    assert settings.supabase_url is None
    assert settings.supabase_publishable_key is None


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


def test_settings_default_temporal_task_queue_tracks_environment() -> None:
    settings = build_settings(app_env="test")

    assert settings.temporal_task_queue == "dari-sessions-test"
    assert settings.pi_kernel_temporal_task_queue == "dari-pi-kernel-test"


def test_settings_allow_temporal_to_be_unconfigured() -> None:
    settings = Settings(
        app_env="prod",
        docs_enabled=False,
        openapi_enabled=False,
        runtime_image_repository_url="us-central1-docker.pkg.dev/test-project/agent-host",
        runtime_image_build_service_account_email="test-builder@test-project.iam.gserviceaccount.com",
        prepared_runtime_registry_service_account_json='{"type":"service_account","client_email":"test-puller@test-project.iam.gserviceaccount.com","private_key":"placeholder"}',
    )

    assert settings.temporal_configured is False
    assert settings.temporal_address is None
    assert settings.temporal_namespace is None


def test_settings_require_prepared_runtime_registry_credentials_outside_test() -> None:
    with pytest.raises(
        ValidationError,
        match="PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON is required.",
    ):
        Settings(
            app_env="prod",
            docs_enabled=False,
            openapi_enabled=False,
            runtime_image_repository_url="us-central1-docker.pkg.dev/test-project/agent-host",
            runtime_image_build_service_account_email="test-builder@test-project.iam.gserviceaccount.com",
        )


def test_settings_reject_partial_temporal_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="test",
            docs_enabled=False,
            openapi_enabled=False,
            temporal_address="temporal.example:7233",
        )


def test_settings_support_legacy_gcs_bucket_env(monkeypatch) -> None:
    _set_runtime_image_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
    monkeypatch.setenv("GCS_BUCKET", "legacy-source-bucket")

    settings = Settings()

    assert settings.source_snapshot_bucket == "legacy-source-bucket"


def test_settings_use_canonical_file_env_names_only(monkeypatch) -> None:
    _set_runtime_image_env(monkeypatch)
    monkeypatch.setenv("TEMPORAL_ADDRESS", "temporal.example:7233")
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "agents")
    monkeypatch.setenv("FILE_BUCKET", "canonical-file-bucket")
    monkeypatch.setenv("FILE_UPLOAD_MAX_SIZE_BYTES", "1234")

    settings = Settings()

    assert settings.file_bucket == "canonical-file-bucket"
    assert settings.file_upload_max_size_bytes == 1234


def test_settings_ignore_undocumented_legacy_file_env_aliases(monkeypatch) -> None:
    _set_runtime_image_env(monkeypatch)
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
