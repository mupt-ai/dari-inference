"""Built-in dashboard starter agent publishing helpers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import tarfile

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import AgentPublishingService, SourceSnapshotService
from agent_host.contracts import CreateAgentRequest, CreateSourceSnapshotRequest
from agent_host.domain import ArchiveFormat

STARTER_AGENT_NAME = "hello-pi"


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
    """Return a minimal bundled source archive for the dashboard starter agent."""
    files = {
        "dari.yml": b"""name: hello-pi
harness: pi

instructions:
  system: prompts/system.md

sandbox:
  provider: e2b
  dockerfile: Dockerfile
  env:
    APP_ENV: example

llm:
  model: openai/gpt-5.5

built_in_tools:
  - read
  - bash
  - edit
  - write

custom_tools:
  - name: repo_search
    path: tools/repo_search
    kind: main
""",
        "Dockerfile": b"FROM node:20-bookworm\n\nWORKDIR /bundle\nCOPY . /bundle\n",
        "prompts/system.md": b"""You are the managed Pi example bundle.
When greeted, always begin your reply with the phrase "PI:".
Use repo_search before answering questions about checked-in files.
""",
        "tools/repo_search/tool.yml": b"""name: repo_search
description: Search the checked-out repository for matching content.
input_schema: input.schema.json
runtime: typescript
handler: handler.ts:main
retries: 2
timeout_seconds: 20
""",
        "tools/repo_search/input.schema.json": b"""{
  "type": "object",
  "properties": {
    "query": {
      "type": "string"
    }
  },
  "required": ["query"],
  "additionalProperties": false
}
""",
        "tools/repo_search/handler.ts": b"""export async function main(input: { query: string }) {
  return {
    matches: [`hello-pi matched: ${input.query}`],
  };
}
""",
    }
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()
