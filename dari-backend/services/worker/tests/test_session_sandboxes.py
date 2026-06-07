from __future__ import annotations

import io
import tarfile
from pathlib import PurePosixPath

import pytest
import yaml

from agent_host.db import Version
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    InMemoryObjectStore,
    LocalRuntimeSandboxProvider,
    PreparedRuntimeDescriptor,
    ResolvedSandboxCredentials,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
    build_managed_source_bundle_root,
)


class FakePreparedRuntimeBackend:
    def __init__(self) -> None:
        self._provider = LocalRuntimeSandboxProvider()

    async def provision_sandbox(self, request):
        return await self._provider.create_sandbox(
            session_id=request.session_id,
            message_id=request.message_id,
            attempt=request.attempt,
            envs=request.runtime_environment,
            metadata=request.metadata,
            timeout_seconds=request.timeout_seconds,
        )

    async def connect_sandbox(
        self,
        *,
        credentials,
        provider_handle_json,
        timeout_seconds,
    ):
        del credentials
        return await self._provider.connect_sandbox(
            sandbox_id=provider_handle_json["sandbox_id"],
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox) -> dict[str, str]:
        return {
            "sandbox_id": sandbox.sandbox_id,
            "backend_name": sandbox.backend_name,
        }


def _build_manager(*, object_store: InMemoryObjectStore) -> SessionSandboxManager:
    return SessionSandboxManager(
        session_factory=object(),  # not exercised by _provision_new_sandbox()
        object_store=object_store,
        source_snapshot_bucket="test-source-snapshots",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {
                ExecutionBackendProvider.E2B: FakePreparedRuntimeBackend(),
            }
        ),
    )


def _build_version(*, execution_mode: str) -> Version:
    custom_tool = {
        "name": "repo_search",
        "source_name": "repo_search",
        "source_path": "tools/repo_search",
        "description": "Search the repository for matching content.",
        "input_schema": "tools/repo_search/input.schema.json",
        "execution_mode": execution_mode,
    }
    if execution_mode == "main":
        custom_tool.update(
            {
                "runtime": "python",
                "handler": "tools/repo_search/handler.py:main",
            }
        )
    return Version(
        id="ver_123",
        agent_id="agt_123",
        source_snapshot_id="src_123",
        manifest_json={
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [custom_tool],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
        },
        source_bundle_key="bundles/agent.tar.gz",
        source_metadata=None,
        runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        created_by_api_key_id=None,
    )


async def _write_source_bundle(
    object_store: InMemoryObjectStore,
    *,
    bucket: str,
    object_key: str,
) -> None:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
        _add_bundle_file(
            bundle,
            "dari.yml",
            yaml.safe_dump(
                {
                    "name": "support-agent",
                    "harness": "pi",
                    "instructions": {"system": "prompts/system.md"},
                    "llm": {"model": "openai/gpt-5.5"},
                    "sandbox": {
                        "provider": "e2b",
                        "provider_api_key_secret": "E2B_API_KEY",
                        "dockerfile": "Dockerfile",
                    },
                },
                sort_keys=False,
            ),
        )
        _add_bundle_file(bundle, "Dockerfile", "FROM python:3.12-bookworm\n")
        _add_bundle_file(
            bundle,
            "tools/repo_search/handler.py",
            "def main(args):\n    return {'ok': True, 'args': args}\n",
        )
        _add_bundle_file(
            bundle,
            "tools/repo_search/input.schema.json",
            '{"type":"object","properties":{"query":{"type":"string"}}}',
        )
        _add_bundle_file(
            bundle,
            "skills/review/SKILL.md",
            "---\n"
            + yaml.safe_dump(
                {"name": "review", "description": "Review code changes."},
                sort_keys=False,
            )
            + "---\n\nReview the current code changes.\n",
        )
        _add_bundle_file(
            bundle,
            "skills/review/checklist.md",
            "- Inspect changed files\n",
        )
    await object_store.write_object(
        bucket=bucket,
        object_key=object_key,
        content_type="application/gzip",
        payload=archive.getvalue(),
    )


def _add_bundle_file(bundle: tarfile.TarFile, path: str, content: str) -> None:
    data = content.encode("utf-8")
    info = tarfile.TarInfo(name=path)
    info.size = len(data)
    info.mode = 0o644
    bundle.addfile(info, io.BytesIO(data))


@pytest.mark.asyncio
async def test_prepared_runtime_session_materializes_bundle_for_main_custom_tools() -> (
    None
):
    object_store = InMemoryObjectStore()
    version = _build_version(execution_mode="main")
    await _write_source_bundle(
        object_store,
        bucket="test-source-snapshots",
        object_key=version.source_bundle_key,
    )
    manager = _build_manager(object_store=object_store)

    sandbox = await manager._provision_new_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version=version,
        source_bundle_bucket="test-source-snapshots",
        source_bundle_sha256=None,
        source_bundle_size_bytes=None,
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="e2b_api_key",
        ),
        prepared_runtime=PreparedRuntimeDescriptor(
            provider=ExecutionBackendProvider.E2B,
            template_id="tpl_123",
        ),
        runtime_environment={},
    )
    try:
        handler_path = str(
            PurePosixPath(build_managed_source_bundle_root(sandbox.workspace_root))
            / "tools"
            / "repo_search"
            / "handler.py"
        )
        assert await sandbox.path_exists(handler_path)
        assert b"return {'ok': True" in await sandbox.read_file(handler_path)
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_prepared_runtime_session_skips_bundle_when_no_main_custom_tools() -> (
    None
):
    object_store = InMemoryObjectStore()
    version = _build_version(execution_mode="external")
    await _write_source_bundle(
        object_store,
        bucket="test-source-snapshots",
        object_key=version.source_bundle_key,
    )
    manager = _build_manager(object_store=object_store)

    sandbox = await manager._provision_new_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version=version,
        source_bundle_bucket="test-source-snapshots",
        source_bundle_sha256=None,
        source_bundle_size_bytes=None,
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="e2b_api_key",
        ),
        prepared_runtime=PreparedRuntimeDescriptor(
            provider=ExecutionBackendProvider.E2B,
            template_id="tpl_123",
        ),
        runtime_environment={},
    )
    try:
        handler_path = str(
            PurePosixPath(build_managed_source_bundle_root(sandbox.workspace_root))
            / "tools"
            / "repo_search"
            / "handler.py"
        )
        assert not await sandbox.path_exists(handler_path)
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_prepared_runtime_session_materializes_bundle_for_managed_skills() -> (
    None
):
    object_store = InMemoryObjectStore()
    version = _build_version(execution_mode="external")
    version.manifest_json["skills"] = [
        {
            "name": "review",
            "source_path": "skills/review",
            "skill_file": "skills/review/SKILL.md",
            "description": "Review code changes.",
        }
    ]
    await _write_source_bundle(
        object_store,
        bucket="test-source-snapshots",
        object_key=version.source_bundle_key,
    )
    manager = _build_manager(object_store=object_store)

    sandbox = await manager._provision_new_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version=version,
        source_bundle_bucket="test-source-snapshots",
        source_bundle_sha256=None,
        source_bundle_size_bytes=None,
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="e2b_api_key",
        ),
        prepared_runtime=PreparedRuntimeDescriptor(
            provider=ExecutionBackendProvider.E2B,
            template_id="tpl_123",
        ),
        runtime_environment={},
    )
    try:
        skill_path = str(
            PurePosixPath(build_managed_source_bundle_root(sandbox.workspace_root))
            / "skills"
            / "review"
            / "SKILL.md"
        )
        assert await sandbox.path_exists(skill_path)
    finally:
        await sandbox.close()
