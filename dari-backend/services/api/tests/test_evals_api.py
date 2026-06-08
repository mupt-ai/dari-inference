from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap_org(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Eval User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=_auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]


def test_eval_lifecycle_with_score_imports() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.eval.user",
            subject="sup_eval_user",
            email="eval@example.test",
        )
        boolean_score = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "Invalid",
                "metric_name": "score",
                "scores": [{"model_id": "openai/gpt-5.5", "score": True}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "SWE-bench Verified",
                "description": "Public benchmark scores.",
                "metric_name": "resolved",
                "metric_unit": "percent",
                "higher_is_better": True,
                "scores": [
                    {
                        "model_id": "openai/gpt-5.5",
                        "score": 87,
                        "notes": "Strong public run.",
                    },
                    {"model_id": "anthropic/claude-sonnet-4-6", "score": 81},
                ],
            },
        )
        eval_id = created.json()["id"]
        listed = client.get(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
        )
        found = client.get(
            f"/v1/organizations/{organization_id}/evals/{eval_id}",
            headers=_auth_headers(token),
        )
        appended = client.post(
            f"/v1/organizations/{organization_id}/evals/{eval_id}/scores",
            headers=_auth_headers(token),
            json={"scores": [{"model_id": "openai/o3", "score": 74}]},
        )
        replaced = client.put(
            f"/v1/organizations/{organization_id}/evals/{eval_id}/scores",
            headers=_auth_headers(token),
            json={"scores": [{"model_id": "openai/gpt-5.5", "score": 88}]},
        )
        updated = client.put(
            f"/v1/organizations/{organization_id}/evals/{eval_id}",
            headers=_auth_headers(token),
            json={
                "name": "SWE-bench Verified 2026",
                "description": None,
                "metric_name": "resolved",
                "metric_unit": "%",
                "higher_is_better": True,
            },
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/evals/{eval_id}",
            headers=_auth_headers(token),
        )
        found_after_delete = client.get(
            f"/v1/organizations/{organization_id}/evals/{eval_id}",
            headers=_auth_headers(token),
        )

    assert boolean_score.status_code == 422
    assert created.status_code == 201
    assert created.json()["visibility"] == "organization"
    assert created.json()["source_kind"] == "user_upload"
    assert created.json()["row_count"] == 2
    assert [row["model_id"] for row in created.json()["scores"]] == [
        "openai/gpt-5.5",
        "anthropic/claude-sonnet-4-6",
    ]
    assert listed.status_code == 200
    assert listed.json()["evals"][0]["id"] == eval_id
    assert listed.json()["evals"][0]["row_count"] == 2
    assert "scores" not in listed.json()["evals"][0]
    assert found.status_code == 200
    assert found.json()["scores"][0]["score"] == 87
    assert appended.status_code == 200
    assert [row["row_index"] for row in appended.json()["scores"]] == [0, 1, 2]
    assert replaced.status_code == 200
    assert replaced.json()["row_count"] == 1
    assert replaced.json()["scores"][0]["score"] == 88
    assert updated.status_code == 200
    assert updated.json()["name"] == "SWE-bench Verified 2026"
    assert updated.json()["metric_unit"] == "%"
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert found_after_delete.status_code == 404
