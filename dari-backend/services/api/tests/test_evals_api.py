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
                "scores": [{"model_id": "openai/gpt-5.5", "score": True}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "SWE-bench Verified",
                "description": "Public benchmark scores.",
                "scores": [
                    {
                        "model_id": "openai/gpt-5.5",
                        "score": 87,
                        "notes": "Strong public run.",
                    },
                    {"model_id": "anthropic/claude-opus-5-5", "score": 81},
                ],
            },
        )
        eval_id = created.json()["id"]
        listed = client.get(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
        )
        listed_by_model = client.get(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            params={"model": ["openai/gpt-5.5", "anthropic/claude-opus-5-5"]},
        )
        listed_by_missing_level = client.get(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            params={"model": "openai/gpt-5.5:high,xhigh"},
        )
        found = client.get(
            f"/v1/organizations/{organization_id}/evals/{eval_id}",
            headers=_auth_headers(token),
        )
        preview_inputs = client.post(
            f"/v1/organizations/{organization_id}/evals/score-preview-inputs",
            headers=_auth_headers(token),
            json={"model_ids": ["openai/gpt-5.5"]},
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
                "min_score": 0,
                "max_score": 200,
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
    assert "visibility" not in created.json()
    assert "source_kind" not in created.json()
    assert created.json()["organization_id"] == organization_id
    assert created.json()["row_count"] == 2
    assert created.json()["min_score"] == 0
    assert created.json()["max_score"] == 100
    assert [row["model_id"] for row in created.json()["scores"]] == [
        "openai/gpt-5.5",
        "anthropic/claude-opus-5-5",
    ]
    assert listed.status_code == 200
    assert listed.json()["evals"][0]["id"] == eval_id
    assert listed.json()["evals"][0]["row_count"] == 2
    assert "scores" not in listed.json()["evals"][0]
    assert listed.json()["evals"][0]["models"] == [
        {"model_id": "openai/gpt-5.5", "thinking_levels": []},
        {"model_id": "anthropic/claude-opus-5-5", "thinking_levels": []},
    ]
    assert [item["id"] for item in listed_by_model.json()["evals"]] == [eval_id]
    assert listed_by_missing_level.json()["evals"] == []
    assert found.status_code == 200
    assert found.json()["scores"][0]["score"] == 87
    assert preview_inputs.status_code == 200
    assert preview_inputs.json()["evals"][0]["id"] == eval_id
    assert "imputation_reference_evals" in preview_inputs.json()
    assert appended.status_code == 200
    assert [row["row_index"] for row in appended.json()["scores"]] == [0, 1, 2]
    assert replaced.status_code == 200
    assert replaced.json()["row_count"] == 1
    assert replaced.json()["scores"][0]["score"] == 88
    assert updated.status_code == 200
    assert updated.json()["name"] == "SWE-bench Verified 2026"
    assert updated.json()["max_score"] == 200
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert found_after_delete.status_code == 404
