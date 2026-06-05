"""FastAPI dependencies for the routing service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
import jwt

from app.auth import SupabaseJwtVerifier, VerifiedSupabaseUser
from app.services.generations import RoutingGenerationRecorder
from app.services.routing_keys import RoutingApiKeyService
from app.settings import Settings, get_settings

bearer_scheme = HTTPBearer(auto_error=False)


def get_app_settings(request: Request) -> Settings:
    """Return app settings attached at startup."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_bearer_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> str | None:
    """Extract an optional bearer token."""
    if credentials is None:
        return None
    return credentials.credentials


def require_bearer_token(token: str | None = Depends(get_bearer_token)) -> str:
    """Require a bearer token."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )
    return token


def get_db_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Return the configured async database session factory."""
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured.")
    if not isinstance(session_factory, async_sessionmaker):
        raise RuntimeError("Invalid database session factory configured.")
    return session_factory


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped async database session."""
    session_factory = get_db_session_factory(request)
    async with session_factory() as session:
        yield session


def get_supabase_jwt_verifier(request: Request) -> SupabaseJwtVerifier:
    """Return the configured Supabase JWT verifier."""
    verifier = getattr(request.app.state, "supabase_jwt_verifier", None)
    if verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase auth is not configured.",
        )
    if not isinstance(verifier, SupabaseJwtVerifier):
        raise RuntimeError("Invalid Supabase JWT verifier configured.")
    return verifier


def get_verified_user(
    token: str = Depends(require_bearer_token),
    verifier: SupabaseJwtVerifier = Depends(get_supabase_jwt_verifier),
) -> VerifiedSupabaseUser:
    """Verify a Supabase user session token."""
    try:
        return verifier.verify_access_token(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid user session",
        ) from exc


def get_routing_api_key_service(request: Request) -> RoutingApiKeyService:
    """Return the routing API key service."""
    service = getattr(request.app.state, "routing_api_key_service", None)
    if service is None:
        raise RuntimeError("Routing API key service is not configured.")
    if not isinstance(service, RoutingApiKeyService):
        raise RuntimeError("Invalid routing API key service configured.")
    return service


async def get_current_routing_user_id(
    session: AsyncSession = Depends(get_db_session),
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
    key_service: RoutingApiKeyService = Depends(get_routing_api_key_service),
) -> str:
    """Resolve or register the shared user row for routing management routes."""
    try:
        user = await key_service.ensure_user(session, verified_user)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return user.id


def get_generation_recorder(request: Request) -> RoutingGenerationRecorder:
    """Return the routing generation recorder."""
    recorder = getattr(request.app.state, "routing_generation_recorder", None)
    if recorder is None:
        raise RuntimeError("Routing generation recorder is not configured.")
    if not isinstance(recorder, RoutingGenerationRecorder):
        raise RuntimeError("Invalid routing generation recorder configured.")
    return recorder
