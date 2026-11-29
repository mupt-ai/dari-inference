"""Tests for the internal route Link's phone sign-in stores users through."""

from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user

INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}


def test_a_phone_sign_in_finds_or_creates_one_user_with_a_personal_org() -> None:
    with build_test_client() as client:
        body = {"supabase_user_id": "sup_phone_1", "phone": "+15551234567"}
        assert client.post("/internal/link/phone-users", json=body).status_code == 401

        first = client.post(
            "/internal/link/phone-users", headers=INTERNAL_HEADERS, json=body
        )
        again = client.post(
            "/internal/link/phone-users", headers=INTERNAL_HEADERS, json=body
        )
        assert first.status_code == 200, first.text
        assert again.json() == first.json()

        bad = client.post(
            "/internal/link/phone-users",
            headers=INTERNAL_HEADERS,
            json={"supabase_user_id": "sup_phone_2", "phone": "5551234567"},
        )
        assert bad.status_code == 422

        # The same person on the app: phone-only, with their personal org.
        token = install_test_supabase_user(
            client.app,
            token="header.phone.one",
            subject="sup_phone_1",
            email=None,
            phone="+15551234567",
            display_name=None,
        )
        me = client.post(
            "/v1/me/bootstrap", headers={"Authorization": f"Bearer {token}"}
        ).json()
        assert me["user_id"] == first.json()["user_id"]
        assert me["email"] is None
        assert me["phone"] == "+15551234567"
        assert [org["name"] for org in me["organizations"]] == ["My Personal"]


def test_a_phone_sign_in_keeps_the_name_the_app_stored() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.phone.named",
            subject="sup_phone_named",
            email=None,
            phone="+15557654321",
            display_name="Ada",
        )
        me = client.post(
            "/v1/me/bootstrap", headers={"Authorization": f"Bearer {token}"}
        )
        assert me.status_code == 200, me.text

        linked = client.post(
            "/internal/link/phone-users",
            headers=INTERNAL_HEADERS,
            json={"supabase_user_id": "sup_phone_named", "phone": "+15557654321"},
        )
        assert linked.status_code == 200, linked.text
        again = client.post(
            "/v1/me/bootstrap", headers={"Authorization": f"Bearer {token}"}
        ).json()
        assert again["display_name"] == "Ada"
