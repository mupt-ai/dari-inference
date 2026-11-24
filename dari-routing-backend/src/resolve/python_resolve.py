"""Answer one resolve with the control plane's own endpoint, for the parity test.

Run from dari-backend/services/api with `uv run python <this file> <database url>`; reads
JSON lines `{"router_id": ..., "payload": {...}}` on stdin and writes one
`{"status": ..., "body": ...}` line per request, as the HTTP route would answer.
Credentials use the insecure test cipher; managed keys come from the
environment; gateway prices stay offline.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, str(Path.cwd()))

from agent_host.application import (  # noqa: E402
    CostEventService,
    EvalService,
    ModelRouterService,
)
from agent_host.application.organizations import OrganizationService  # noqa: E402
from agent_host.application.routing_model_catalog import gateway_prices  # noqa: E402
from agent_host.contracts import ResolveRouterPayload  # noqa: E402
from agent_host.execution import SubscriptionOAuthClient  # noqa: E402
from agent_host.execution.credential_ciphers import InsecureTestCredentialCipher  # noqa: E402
from agent_host.execution.managed_keys import ManagedKeyConfig  # noqa: E402
from agent_host.execution.organization_credentials import (  # noqa: E402
    OrganizationCredentialResolver,
)
from app.routes.internal.routing import resolve_model_router  # noqa: E402


class _NoPrices:
    async def prices(self):
        return {}


async def main(database_url: str) -> None:
    gateway_prices._feeds = {slug: _NoPrices() for slug in gateway_prices._feeds}
    engine = create_async_engine(
        database_url.replace("postgres://", "postgresql+asyncpg://", 1)
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    cipher = InsecureTestCredentialCipher()
    service = ModelRouterService(
        cipher=cipher,
        organization_service=OrganizationService(invitation_email_sender=None),
        managed_key_resolver=ManagedKeyConfig.from_env(),
        organization_credential_resolver=OrganizationCredentialResolver(
            # Seeded tokens never need a refresh, so no provider is reached.
            cipher=cipher,
            oauth_client=SubscriptionOAuthClient(()),
        ),
    )
    settings = SimpleNamespace(routing_internal_token="parity")
    for line in sys.stdin:
        request = json.loads(line)
        async with sessions() as session:
            try:
                body = await resolve_model_router(
                    request["router_id"],
                    ResolveRouterPayload.model_validate(request["payload"]),
                    internal_token="parity",
                    settings=settings,
                    session=session,
                    service=service,
                    eval_service=EvalService(),
                    cost_event_service=CostEventService(),
                )
                answer = {"status": 200, "body": json.loads(body.model_dump_json())}
            except HTTPException as exc:
                answer = {
                    "status": exc.status_code,
                    "body": {"detail": jsonable_encoder(exc.detail)},
                }
        print(json.dumps(answer), flush=True)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
