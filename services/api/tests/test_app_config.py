from tests.helpers import build_settings, build_test_client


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
