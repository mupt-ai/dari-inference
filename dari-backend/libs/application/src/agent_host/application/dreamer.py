"""Each user's dreamer: a Daytona sandbox that works on their behalf.

A dreamer belongs to one user in one organization. Starting it creates an
ephemeral sandbox whose only credential is a fresh dreamer key (see
``organizations.API_KEY_TYPE_DREAMER``): it routes model calls through the
organization's routers on the user's subscriptions, and reads the user's own
conversations. Stopping it deletes the sandbox and revokes the key. The
sandbox also stops on its own after DREAMER_IDLE_STOP_MINUTES without
activity, and after DREAMER_LIFETIME regardless; the key expires with it.

What must outlive a sandbox goes under DREAMER_HOME, the user's directory on
a Daytona volume shared by every dreamer. Files there can be written whole and
deleted but not appended to or edited in place, so work in a local directory
and copy results (or an archive of them) there.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db.models import User
from agent_host.execution.daytona import DaytonaClient, DaytonaSandbox

from .organizations import OrganizationService, _require_membership

DREAMER_HOME = "/home/daytona/dreamer"
DREAMER_LIFETIME = timedelta(hours=12)
DREAMER_IDLE_STOP_MINUTES = 30
DREAMER_VOLUME = "dari-dreamers"
DREAMER_MAX_COMMAND_SECONDS = 600


@dataclass(frozen=True, slots=True)
class DreamerStatus:
    """Whether the user's dreamer sandbox is running, and since when."""

    running: bool
    # False when this deployment has no Daytona key: the dreamer is off.
    available: bool = True
    sandbox_id: str | None = None
    started_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DreamerCommandResult:
    """A command the dreamer ran: its exit code and combined output."""

    exit_code: int
    output: str


class DreamerService:
    """Start, stop, and run commands in each user's dreamer sandbox."""

    def __init__(
        self,
        *,
        sandboxes: DaytonaClient | None,
        organization_service: OrganizationService,
        api_url: str | None,
        routing_url: str | None,
    ) -> None:
        self._sandboxes = sandboxes
        self._organizations = organization_service
        self._api_url = api_url
        self._routing_url = routing_url

    async def status(
        self, session: AsyncSession, organization_id: str, *, user_id: str
    ) -> DreamerStatus:
        await _require_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        if self._sandboxes is None:
            return DreamerStatus(running=False, available=False)
        return _status(await self._find(organization_id, user_id))

    async def start(
        self, session: AsyncSession, organization_id: str, *, user_id: str
    ) -> DreamerStatus:
        """Start the user's dreamer, or return the one already running."""
        await _require_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        sandboxes = self._client()
        await _lock_user(session, user_id)
        running = await self._find(organization_id, user_id)
        if running is not None:
            return _status(running)
        if self._api_url is None or self._routing_url is None:
            raise RuntimeError(
                "Dreamer sandboxes need the public API and routing URLs."
            )
        key = await self._organizations.issue_dreamer_api_key(
            session,
            organization_id,
            user_id=user_id,
            expires_at=datetime.now(tz=UTC) + DREAMER_LIFETIME,
        )
        volume_id = await sandboxes.ensure_volume(DREAMER_VOLUME)
        sandbox = await sandboxes.create_sandbox(
            labels=_labels(organization_id, user_id),
            env={
                "DARI_API_URL": self._api_url,
                "DARI_API_KEY": key,
                "DARI_ROUTING_URL": self._routing_url,
                "DARI_DREAMER_HOME": DREAMER_HOME,
                # Claude Code and OpenAI-compatible clients route through
                # Dari's default router with the same key.
                "ANTHROPIC_BASE_URL": self._routing_url,
                "ANTHROPIC_AUTH_TOKEN": key,
                "ANTHROPIC_API_KEY": "",
                "OPENAI_BASE_URL": f"{self._routing_url}/v1",
                "OPENAI_API_KEY": key,
            },
            volume_id=volume_id,
            mount_path=DREAMER_HOME,
            volume_subpath=f"organizations/{organization_id}/users/{user_id}",
            auto_stop_minutes=DREAMER_IDLE_STOP_MINUTES,
            ttl_minutes=int(DREAMER_LIFETIME.total_seconds() // 60),
        )
        try:
            await session.commit()
        except Exception:
            await sandboxes.delete_sandbox(sandbox.id)
            raise
        return _status(sandbox)

    async def stop(
        self, session: AsyncSession, organization_id: str, *, user_id: str
    ) -> DreamerStatus:
        """Delete the user's dreamer sandbox and revoke its key."""
        await _require_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        sandboxes = self._client()
        await _lock_user(session, user_id)
        running = await self._find(organization_id, user_id)
        if running is not None:
            await sandboxes.delete_sandbox(running.id)
        await self._organizations.revoke_dreamer_api_keys(
            session, organization_id, user_id=user_id
        )
        await session.commit()
        return DreamerStatus(running=False)

    async def run(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        command: str,
        timeout_seconds: int,
    ) -> DreamerCommandResult:
        """Run a shell command in the user's running dreamer."""
        await _require_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        if not command.strip():
            raise ValueError("Command must be non-empty.")
        if not 1 <= timeout_seconds <= DREAMER_MAX_COMMAND_SECONDS:
            raise ValueError(
                f"Timeout must be between 1 and {DREAMER_MAX_COMMAND_SECONDS} seconds."
            )
        running = await self._find(organization_id, user_id)
        if running is None:
            raise DreamerNotRunningError("The dreamer is not running; start it first.")
        result = await self._client().execute(
            running, command, timeout_seconds=timeout_seconds
        )
        return DreamerCommandResult(exit_code=result.exit_code, output=result.output)

    async def _find(self, organization_id: str, user_id: str) -> DaytonaSandbox | None:
        sandbox = await self._client().find_sandbox(_labels(organization_id, user_id))
        # A sandbox that stopped is being deleted; it no longer counts.
        return (
            sandbox
            if sandbox is not None
            and sandbox.state in ("started", "starting", "creating")
            else None
        )

    def _client(self) -> DaytonaClient:
        if self._sandboxes is None:
            raise RuntimeError("Dreamer sandboxes are not configured.")
        return self._sandboxes


class DreamerNotRunningError(RuntimeError):
    """A command was sent to a dreamer that is not running."""


async def _lock_user(session: AsyncSession, user_id: str) -> None:
    # Serializes one user's starts and stops until the transaction ends, so
    # two concurrent starts cannot each create a sandbox.
    await session.get(User, user_id, with_for_update=True)


def _labels(organization_id: str, user_id: str) -> dict[str, str]:
    return {
        "dari_dreamer": "1",
        "dari_organization": organization_id,
        "dari_user": user_id,
    }


def _status(sandbox: DaytonaSandbox | None) -> DreamerStatus:
    if sandbox is None:
        return DreamerStatus(running=False)
    return DreamerStatus(
        running=True,
        sandbox_id=sandbox.id,
        started_at=datetime.fromisoformat(sandbox.created_at.replace("Z", "+00:00")),
    )
