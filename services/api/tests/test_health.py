from tests.helpers import build_test_client


def test_healthz_returns_service_metadata() -> None:
    with build_test_client() as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["app_env"] == "test"
    assert response.json()["api_prefix"] == "/v1"
    assert response.headers["X-Request-Id"].startswith("req_")


def test_healthz_preserves_incoming_request_id() -> None:
    with build_test_client() as client:
        response = client.get("/healthz", headers={"X-Request-Id": "req_from_client"})

    assert response.status_code == 200
    assert response.headers["X-Request-Id"] == "req_from_client"
    assert response.json()["request_id"] == "req_from_client"


def test_healthz_rejects_invalid_request_id_characters() -> None:
    with build_test_client() as client:
        response = client.get("/healthz", headers={"X-Request-Id": "bad request id"})

    assert response.status_code == 200
    assert response.headers["X-Request-Id"].startswith("req_")
    assert response.headers["X-Request-Id"] != "bad request id"
    assert response.json()["request_id"].startswith("req_")


def test_healthz_rejects_oversized_request_id() -> None:
    oversized_request_id = "a" * 129

    with build_test_client() as client:
        response = client.get(
            "/healthz",
            headers={"X-Request-Id": oversized_request_id},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-Id"].startswith("req_")
    assert response.headers["X-Request-Id"] != oversized_request_id
    assert response.json()["request_id"].startswith("req_")
