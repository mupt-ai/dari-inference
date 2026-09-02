from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_dari_evals_require_auth_and_filter_exact_values() -> None:
    with build_test_client() as client:
        unauthenticated = client.get("/v1/organizations/current/dari-evals")
        token = install_test_supabase_user(
            client.app,
            token="header.official.eval-user",
            subject="sup_official_eval_user",
            email="official-evals@example.test",
            display_name="Official Eval User",
        )
        bootstrapped = client.post(
            "/v1/me/bootstrap", headers=_auth_headers(token)
        )
        organization_id = bootstrapped.json()["organizations"][0]["id"]
        response = client.get(
            f"/v1/organizations/{organization_id}/dari-evals",
            params={"model_id": "moonshotai/Kimi-K3"},
            headers=_auth_headers(token),
        )
        api_key_response = client.get(
            "/v1/organizations/current/dari-evals",
            headers=_auth_headers("official-evals-test-api-key"),
        )

    assert unauthenticated.status_code == 401
    assert api_key_response.status_code == 200
    assert api_key_response.json()["observations"]
    assert response.status_code == 200
    payload = response.json()
    assert {item["model_id"] for item in payload["coverage"]} == {
        "moonshotai/Kimi-K3"
    }
    assert payload["observations"]
    assert all(
        item["model_id"] == "moonshotai/Kimi-K3"
        for item in payload["observations"]
    )
    assert all(item["thinking_level"] == "max" for item in payload["observations"])
