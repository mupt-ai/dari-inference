"""Built-in dashboard starter agent helpers."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import io
from pathlib import Path
import tarfile

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import CreateSourceSnapshotRequest, PublishAgentVersionRequest
from agent_host.db import Agent
from agent_host.domain import ArchiveFormat, generate_prefixed_id

from .publishing import AgentPublishingService
from .source_snapshots import SourceSnapshotService

STARTER_AGENT_NAME = "hello-flue"
STARTER_AGENT_PUBLISH_STATUS_PUBLISHING = "publishing"
STARTER_AGENT_PUBLISH_STATUS_READY = "ready"
STARTER_AGENT_PUBLISH_STATUS_FAILED = "failed"
_TEMPLATE_ROOT = Path(__file__).with_name("starter_agent_templates")
_STARTER_TEMPLATE_ROOT = _TEMPLATE_ROOT / STARTER_AGENT_NAME


@dataclass(frozen=True)
class StarterAgentPublication:
    """Existing or newly created starter agent identifiers."""

    agent_id: str
    version_id: str | None
    active_version_id: str | None
    publish_status: str = STARTER_AGENT_PUBLISH_STATUS_READY
    publish_failure_reason: str | None = None


class StarterAgentNotFoundError(RuntimeError):
    """Raised when a starter publish is requested for a non-starter agent."""


async def ensure_hello_flue_starter_agent(
    session: AsyncSession,
    *,
    organization_id: str,
    publishing_service: AgentPublishingService,
) -> StarterAgentPublication:
    """Ensure the dashboard starter agent shell exists."""
    existing_agents = await publishing_service.list_agents(
        session,
        principal_id=organization_id,
    )
    for agent in existing_agents:
        if agent.name != STARTER_AGENT_NAME:
            continue
        if (
            agent.active_version_id is None
            and agent.publish_status != STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
        ):
            record = await session.get(Agent, agent.id)
            if record is not None:
                record.publish_status = STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
                record.publish_failure_reason = None
                await session.commit()
        return StarterAgentPublication(
            agent_id=agent.id,
            version_id=agent.active_version_id,
            active_version_id=agent.active_version_id,
            publish_status=(
                STARTER_AGENT_PUBLISH_STATUS_READY
                if agent.active_version_id is not None
                else STARTER_AGENT_PUBLISH_STATUS_PUBLISHING
            ),
            publish_failure_reason=None,
        )

    agent_id = generate_prefixed_id("agt")
    session.add(
        Agent(
            id=agent_id,
            name=STARTER_AGENT_NAME,
            organization_id=organization_id,
            publish_status=STARTER_AGENT_PUBLISH_STATUS_PUBLISHING,
            publish_failure_reason=None,
        )
    )
    await session.commit()
    return StarterAgentPublication(
        agent_id=agent_id,
        version_id=None,
        active_version_id=None,
        publish_status=STARTER_AGENT_PUBLISH_STATUS_PUBLISHING,
        publish_failure_reason=None,
    )


async def publish_hello_flue_starter_agent(
    session: AsyncSession,
    *,
    agent_id: str,
    organization_id: str,
    user_id: str,
    source_snapshot_service: SourceSnapshotService,
    publishing_service: AgentPublishingService,
) -> StarterAgentPublication:
    """Publish the starter agent's initial version."""
    existing_agents = await publishing_service.list_agents(
        session,
        principal_id=organization_id,
    )
    starter_agent = next(
        (
            agent
            for agent in existing_agents
            if agent.id == agent_id and agent.name == STARTER_AGENT_NAME
        ),
        None,
    )
    if starter_agent is None:
        raise StarterAgentNotFoundError(f"Unknown starter agent {agent_id!r}.")
    if starter_agent.active_version_id is not None:
        record = await session.get(Agent, starter_agent.id)
        if (
            record is not None
            and record.publish_status != STARTER_AGENT_PUBLISH_STATUS_READY
        ):
            record.publish_status = STARTER_AGENT_PUBLISH_STATUS_READY
            record.publish_failure_reason = None
            await session.commit()
        return StarterAgentPublication(
            agent_id=starter_agent.id,
            version_id=starter_agent.active_version_id,
            active_version_id=starter_agent.active_version_id,
            publish_status=STARTER_AGENT_PUBLISH_STATUS_READY,
            publish_failure_reason=None,
        )

    archive_bytes = _build_hello_flue_archive_bytes()
    snapshot = await source_snapshot_service.ingest_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            archive_format=ArchiveFormat.TAR_GZ,
            metadata={
                "example": STARTER_AGENT_NAME,
                "source": "dashboard",
                "starter_agent_id": agent_id,
            },
        ),
        archive_bytes=archive_bytes,
        principal_id=organization_id,
    )
    created = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=agent_id,
            source_snapshot_id=snapshot.source_snapshot_id,
        ),
        principal_id=organization_id,
        user_id=user_id,
    )
    record = await session.get(Agent, created.agent_id)
    if record is not None:
        record.publish_status = STARTER_AGENT_PUBLISH_STATUS_READY
        record.publish_failure_reason = None
        await session.commit()
    return StarterAgentPublication(
        agent_id=created.agent_id,
        version_id=created.version_id,
        active_version_id=created.version_id,
        publish_status=STARTER_AGENT_PUBLISH_STATUS_READY,
        publish_failure_reason=None,
    )


async def mark_hello_flue_starter_agent_publish_failed(
    session: AsyncSession,
    *,
    agent_id: str,
    organization_id: str,
    failure_reason: str,
) -> None:
    """Persist the terminal failure state for a starter-agent publish."""
    record = await session.get(Agent, agent_id)
    if record is None or record.organization_id != organization_id:
        return
    if record.active_version_id is not None:
        record.publish_status = STARTER_AGENT_PUBLISH_STATUS_READY
        record.publish_failure_reason = None
    else:
        record.publish_status = STARTER_AGENT_PUBLISH_STATUS_FAILED
        record.publish_failure_reason = _truncate_failure_reason(failure_reason)
    await session.commit()


def _truncate_failure_reason(value: str) -> str:
    normalized = " ".join(value.strip().split())
    if not normalized:
        return "Starter agent deployment failed."
    if len(normalized) <= 1000:
        return normalized
    return f"{normalized[:997]}..."


def _build_hello_flue_archive_bytes() -> bytes:
    """Return a bundled source archive for the dashboard starter agent."""
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gzip_file:
        with tarfile.open(
            fileobj=gzip_file, mode="w", format=tarfile.PAX_FORMAT
        ) as archive:
            for source_path in sorted(
                path for path in _STARTER_TEMPLATE_ROOT.rglob("*") if path.is_file()
            ):
                relative_path = source_path.relative_to(
                    _STARTER_TEMPLATE_ROOT
                ).as_posix()
                payload = source_path.read_bytes()
                member = tarfile.TarInfo(relative_path)
                member.size = len(payload)
                member.mode = 0o644
                member.mtime = 0
                archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()
