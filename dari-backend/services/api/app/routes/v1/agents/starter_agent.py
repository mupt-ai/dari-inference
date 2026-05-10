"""Built-in dashboard starter agent publishing helpers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import tarfile

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import AgentPublishingService, SourceSnapshotService
from agent_host.contracts import CreateAgentRequest, CreateSourceSnapshotRequest
from agent_host.domain import ArchiveFormat

STARTER_AGENT_NAME = "hello-pi"
_TEMPLATE_ROOT = Path(__file__).with_name("starter_agent_templates")
_HELLO_PI_TEMPLATE_ROOT = _TEMPLATE_ROOT / STARTER_AGENT_NAME


@dataclass(frozen=True)
class StarterAgentPublication:
    """Existing or newly published starter agent identifiers."""

    agent_id: str
    version_id: str
    active_version_id: str


async def ensure_hello_pi_starter_agent(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    source_snapshot_service: SourceSnapshotService,
    publishing_service: AgentPublishingService,
) -> StarterAgentPublication:
    """Publish the built-in Hello Pi starter agent for one dashboard org."""
    existing_agents = await publishing_service.list_agents(
        session,
        principal_id=organization_id,
    )
    for agent in existing_agents:
        if agent.name == STARTER_AGENT_NAME and agent.active_version_id is not None:
            return StarterAgentPublication(
                agent_id=agent.id,
                version_id=agent.active_version_id,
                active_version_id=agent.active_version_id,
            )

    archive_bytes = _build_hello_pi_archive_bytes()
    snapshot = await source_snapshot_service.ingest_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            archive_format=ArchiveFormat.TAR_GZ,
            metadata={"example": STARTER_AGENT_NAME, "source": "dashboard"},
        ),
        archive_bytes=archive_bytes,
        principal_id=organization_id,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name=STARTER_AGENT_NAME,
            source_snapshot_id=snapshot.source_snapshot_id,
            runtime_metadata={"agent_host": {"starter_agent": True}},
        ),
        principal_id=organization_id,
        user_id=user_id,
    )
    return StarterAgentPublication(
        agent_id=created.agent_id,
        version_id=created.version_id,
        active_version_id=created.active_version_id,
    )


def _build_hello_pi_archive_bytes() -> bytes:
    """Return a bundled source archive for the dashboard starter agent."""
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        for source_path in sorted(
            path for path in _HELLO_PI_TEMPLATE_ROOT.rglob("*") if path.is_file()
        ):
            relative_path = source_path.relative_to(_HELLO_PI_TEMPLATE_ROOT).as_posix()
            payload = source_path.read_bytes()
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()
