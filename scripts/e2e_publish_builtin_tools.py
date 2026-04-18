"""E2E verification that manifest-declared built-in tools land in runtime_metadata.

Run inside the compose `api` container (uv run python) after the stack is up.
See AGENTS.md > "End-to-end testing via Compose" for the full recipe.

Environment overrides:
  E2E_MANIFEST_BUILTINS  Comma-separated built-in tool names to put in the
                         manifest (default: "grep,ls,read"). Set to "" to
                         exercise the default-fallback path.
  E2E_TOOLS_BLOCK        Raw YAML `tools:` block to splice into dari.yml
                         (default mirrors E2E_MANIFEST_BUILTINS). Set to ""
                         to omit the block entirely.
  E2E_EXPECTED_BUILTINS  Comma-separated names expected in
                         runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools.
                         Unset means: expect tool_profile to be absent.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import tarfile
import uuid

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_host.application import (
    AgentPublishingService,
    InlineAgentPublishingService,
    SourceSnapshotService,
)
from agent_host.contracts import (
    AgentManifest,
    CreateInlineAgentRequest,
    InlineSourceBundle,
)
from agent_host.db import (
    Organization,
    OrganizationCredential,
    User,
    Version,
)
from agent_host.domain import SourceSnapshotOrigin
from agent_host.execution import (
    InMemoryPreparedRuntimeBuilder,
    InMemorySourceSnapshotObjectStore,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)

DEFAULT_BUILTINS = "grep,ls,read"
DEFAULT_TOOLS_BLOCK = "tools:\n  - name: grep\n  - name: ls\n  - name: read\n"

TOOLS_BLOCK = os.environ.get("E2E_TOOLS_BLOCK", DEFAULT_TOOLS_BLOCK)
MANIFEST_BUILTINS = os.environ.get("E2E_MANIFEST_BUILTINS", DEFAULT_BUILTINS)

DARI_YML = f"""\
name: e2e-builtin-tools-agent
harness: pi
instructions:
  system: prompts/system.md
runtime:
  dockerfile: Dockerfile
sandbox:
  provider: e2b
  provider_api_key_secret: E2B_API_KEY
{TOOLS_BLOCK}""".encode()

SYSTEM_PROMPT = b"You are a helpful agent.\n"
DOCKERFILE = b"FROM alpine\n"


def build_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, contents in [
            ("dari.yml", DARI_YML),
            ("prompts/system.md", SYSTEM_PROMPT),
            ("Dockerfile", DOCKERFILE),
        ]:
            info = tarfile.TarInfo(name=name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return buffer.getvalue()


async def seed_principal(session, organization_id: str) -> None:
    cipher = InsecureTestCredentialCipher()
    secret_value = "e2b-secret-value"
    ciphertext = await cipher.encrypt(secret_value)
    user = User(
        id=f"usr_{organization_id}",
        supabase_user_id=f"sup_{organization_id}",
        email=f"{organization_id}@example.test",
        display_name="Test User",
    )
    org = Organization(
        id=organization_id,
        name="E2E Org",
        slug=f"e2e-{organization_id}",
        created_by_user_id=user.id,
        personal_owner_user_id=None,
    )
    session.add_all([user, org])
    await session.flush()
    session.add(
        OrganizationCredential(
            id=f"cred_{organization_id}_e2b",
            organization_id=organization_id,
            name="E2B_API_KEY",
            ciphertext=ciphertext,
            kms_key_name="test-kms-key",
            value_fingerprint=hashlib.sha256(secret_value.encode()).hexdigest(),
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
    )
    await session.flush()


class _SessionFactoryContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return None


async def main() -> None:
    engine = create_async_engine(
        "postgresql+asyncpg://agent_host_app:agent_host_dev@postgres:5432/agent_host",
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_id = f"org_e2e_{uuid.uuid4().hex[:10]}"

    async with session_factory() as session:
        await seed_principal(session, organization_id=organization_id)
        await session.commit()

    object_store = InMemorySourceSnapshotObjectStore()
    archive_bytes = build_archive()
    source = InlineSourceBundle(
        archive_bytes=archive_bytes,
        archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
        size_bytes=len(archive_bytes),
        origin=SourceSnapshotOrigin.LOCAL_CLI,
    )

    manifest_built_ins = [
        {"name": name, "execution_mode": "main"}
        for name in MANIFEST_BUILTINS.split(",")
        if name
    ]
    manifest = AgentManifest.from_object(
        {
            "name": "e2e-builtin-tools-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "runtime": {"dockerfile": "Dockerfile"},
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
            },
            "built_in_tools": manifest_built_ins,
            "custom_tools": [],
        }
    )

    async with session_factory() as session:
        resolver = OrganizationCredentialResolver(
            lambda: _SessionFactoryContext(session),
            cipher=InsecureTestCredentialCipher(),
        )
        publishing = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )
        source_snapshot_service = SourceSnapshotService(
            bucket="local-source-snapshots",
            object_store=object_store,
        )
        inline = InlineAgentPublishingService(
            session=session,
            source_snapshot_service=source_snapshot_service,
            publishing_service=publishing,
        )
        result = await inline.create_agent(
            CreateInlineAgentRequest(
                name="e2e-builtin-tools-agent",
                manifest=manifest,
                source=source,
            ),
            principal_id=organization_id,
        )
        await session.commit()

    async with session_factory() as session:
        version = await session.get(Version, result.version_id)
        assert version is not None, "Version not persisted"
        runtime_metadata = version.runtime_metadata_json or {}
        tool_profile = (
            runtime_metadata.get("agent_host", {})
            .get("managed_resources", {})
            .get("tool_profile")
        )
        print("version_id:", version.id)
        print("tool_profile:", tool_profile)

        expected = os.environ.get("E2E_EXPECTED_BUILTINS")
        actual = tool_profile.get("builtin_tools") if tool_profile else None
        if expected is None:
            assert tool_profile is None, (
                f"expected tool_profile absent, got {tool_profile!r}"
            )
            print("OK: tool_profile absent (pi-worker uses the 4-tool default)")
        else:
            expected_list = [name for name in expected.split(",") if name]
            assert actual == expected_list, (
                f"expected {expected_list!r}, got {actual!r}"
            )
            print("OK: builtin_tools matches manifest")


asyncio.run(main())
