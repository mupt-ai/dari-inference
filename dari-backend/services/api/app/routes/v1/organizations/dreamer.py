"""The caller's dreamer sandbox: status, start, stop, and running commands.

Dashboard sessions and management keys reach these routes; the dreamer's own
key does not, so a dreamer cannot start, stop, or command itself.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    DreamerNotRunningError,
    DreamerService,
    DreamerStatus,
    OrganizationNotFoundError,
)
from agent_host.application.dreamer import (
    DREAMER_HOME,
    DREAMER_IDLE_STOP_MINUTES,
    DREAMER_LIFETIME,
    DREAMER_MAX_COMMAND_SECONDS,
)
from agent_host.execution import DaytonaError
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/dreamer", tags=["organizations"]
)


class DreamerStatusBody(BaseModel):
    running: bool
    # False when this deployment has the dreamer off.
    available: bool
    sandbox_id: str | None
    started_at: datetime | None
    # Where files that outlive the sandbox go.
    home: str = DREAMER_HOME
    idle_stop_minutes: int = DREAMER_IDLE_STOP_MINUTES
    lifetime_minutes: int = int(DREAMER_LIFETIME.total_seconds() // 60)


class DreamerRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(min_length=1, max_length=20_000)
    timeout_seconds: int = Field(default=120, ge=1, le=DREAMER_MAX_COMMAND_SECONDS)


class DreamerRunBody(BaseModel):
    exit_code: int
    output: str


def get_dreamer_service(request: Request) -> DreamerService:
    return request.app.state.dreamer_service


@router.get("", response_model=DreamerStatusBody)
async def get_dreamer(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: DreamerService = Depends(get_dreamer_service),
) -> DreamerStatusBody:
    with _errors():
        return _body(
            await service.status(session, org.organization_id, user_id=org.user_id)
        )


@router.post("/start", response_model=DreamerStatusBody)
async def start_dreamer(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: DreamerService = Depends(get_dreamer_service),
) -> DreamerStatusBody:
    with _errors():
        return _body(
            await service.start(session, org.organization_id, user_id=org.user_id)
        )


@router.post("/stop", response_model=DreamerStatusBody)
async def stop_dreamer(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: DreamerService = Depends(get_dreamer_service),
) -> DreamerStatusBody:
    with _errors():
        return _body(
            await service.stop(session, org.organization_id, user_id=org.user_id)
        )


@router.post("/run", response_model=DreamerRunBody)
async def run_in_dreamer(
    payload: DreamerRunPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: DreamerService = Depends(get_dreamer_service),
) -> DreamerRunBody:
    with _errors():
        result = await service.run(
            session,
            org.organization_id,
            user_id=org.user_id,
            command=payload.command,
            timeout_seconds=payload.timeout_seconds,
        )
    return DreamerRunBody(exit_code=result.exit_code, output=result.output)


def _body(status: DreamerStatus) -> DreamerStatusBody:
    return DreamerStatusBody(
        running=status.running,
        available=status.available,
        sandbox_id=status.sandbox_id,
        started_at=status.started_at,
    )


@contextmanager
def _errors() -> Generator[None]:
    try:
        yield
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DreamerNotRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DaytonaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
