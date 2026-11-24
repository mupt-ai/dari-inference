"""Integration tests for default-routing resolution and router lifecycle."""

from __future__ import annotations


from sqlalchemy import event
from sqlalchemy.engine import Engine

from tests.helpers import build_test_client, install_test_supabase_user




def test_listing_routers_loads_router_rows_once_for_the_list() -> None:
    with build_test_client() as client:
        token, organization_id = bootstrap_org(
            client,
            token="header.list_queries.signature",
            subject="sup_list_queries",
            email="list-queries@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"

        def listing_queries() -> int:
            statements: list[str] = []

            def record(_conn, _cursor, statement, *_args) -> None:
                statements.append(statement)

            event.listen(Engine, "before_cursor_execute", record)
            try:
                assert (
                    client.get(routers_url, headers=auth_headers(token)).status_code
                    == 200
                )
            finally:
                event.remove(Engine, "before_cursor_execute", record)
            return len(statements)

        one = listing_queries()
        for name in ("Second Router", "Third Router"):
            created = client.post(
                routers_url,
                headers=auth_headers(token),
                json={
                    "name": name,
                    "enabled_models": ["openai/gpt-5.6-sol"],
                    "provider_keys": {"openai": "sk-list"},
                },
            )
            assert created.status_code == 201

        # Bindings, models, and coding agents load once for the whole list;
        # only each router's model catalog lookup (3 queries) is per router.
        assert listing_queries() - one == 2 * 3


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def bootstrap_org(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Routing User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]
