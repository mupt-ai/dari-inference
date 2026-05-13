from __future__ import annotations

import io
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest

from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.sandboxes.e2b import E2BPreparedRuntimeBuilder
from agent_host.execution.sandboxes.e2b.prepared_runtime import (
    _build_base_image_template,
    _write_managed_base_dockerfile,
)
from agent_host.execution.runtime import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
    clear_manifest_sandbox_prepared_runtime_metadata,
    extract_manifest_sandbox_prepared_runtime_metadata,
    merge_manifest_sandbox_prepared_runtime_metadata,
)


def test_build_prepared_runtime_ref_is_deterministic_and_normalized() -> None:
    assert (
        build_prepared_runtime_ref(
            version_id="ver_ABC123",
            provider=ExecutionBackendProvider.E2B,
        )
        == "dari-abc123-manifest-e2b"
    )


def test_manifest_sandbox_prepared_runtime_metadata_round_trips() -> None:
    merged = merge_manifest_sandbox_prepared_runtime_metadata(
        {"agent_host": {"managed_resources": {"system_prompt": "hi"}}},
        prepared_runtime=PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-abc123-manifest-e2b",
            metadata_json={"template_id": "tpl_123"},
        ),
    )

    assert merged == {
        "agent_host": {
            "managed_resources": {"system_prompt": "hi"},
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": "tpl_123",
            },
        }
    }
    extracted = extract_manifest_sandbox_prepared_runtime_metadata(merged)
    assert extracted is not None
    assert extracted.provider is ExecutionBackendProvider.E2B
    assert extracted.template_id == "tpl_123"
    assert clear_manifest_sandbox_prepared_runtime_metadata(merged) == {
        "agent_host": {"managed_resources": {"system_prompt": "hi"}}
    }


def _build_archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, contents in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return buffer.getvalue()


def _read_archive_members(archive_bytes: bytes) -> dict[str, bytes]:
    members: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            extracted = archive.extractfile(member)
            assert extracted is not None
            with extracted:
                members[member.name] = extracted.read()
    return members


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_uses_manifest_sandbox_provider_api_key() -> (
    None
):
    observed: dict[str, object] = {}

    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str | None,
        prepared_ref: str,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> SimpleNamespace:
        observed["api_key"] = api_key
        observed["source_archive_bytes"] = source_archive_bytes
        observed["dockerfile_path"] = dockerfile_path
        observed["prepared_ref"] = prepared_ref
        observed["cpu_count"] = cpu_count
        observed["memory_mb"] = memory_mb
        return SimpleNamespace(template_id="tpl_manifest", name=prepared_ref)

    builder = E2BPreparedRuntimeBuilder(
        build_template_from_archive=build_template_from_archive,
    )

    archive_bytes = _build_archive({"Dockerfile": b"FROM alpine"})
    result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_abc",
            source_archive_bytes=archive_bytes,
            dockerfile_path="Dockerfile",
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="manifest-e2b-key",
        )
    )

    assert observed["api_key"] == "manifest-e2b-key"
    assert observed["source_archive_bytes"] == archive_bytes
    assert observed["dockerfile_path"] == "Dockerfile"
    assert observed["prepared_ref"] == "dari-abc-manifest-e2b"
    assert observed["cpu_count"] is None
    assert observed["memory_mb"] is None
    assert result.provider is ExecutionBackendProvider.E2B
    assert result.prepared_ref == "dari-abc-manifest-e2b"
    assert result.metadata_json == {"template_id": "tpl_manifest"}


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_forwards_cpu_and_memory_limits() -> None:
    observed: dict[str, object] = {}

    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str | None,
        prepared_ref: str,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> SimpleNamespace:
        observed["cpu_count"] = cpu_count
        observed["memory_mb"] = memory_mb
        del api_key, source_archive_bytes, dockerfile_path, prepared_ref
        return SimpleNamespace(template_id="tpl_manifest")

    builder = E2BPreparedRuntimeBuilder(
        build_template_from_archive=build_template_from_archive,
    )

    archive_bytes = _build_archive({"Dockerfile": b"FROM alpine"})
    await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_abc",
            source_archive_bytes=archive_bytes,
            dockerfile_path="Dockerfile",
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="manifest-e2b-key",
            cpu_count=4,
            memory_mb=8192,
        )
    )

    assert observed["cpu_count"] == 4
    assert observed["memory_mb"] == 8192


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_augments_archive_for_managed_typescript_tools() -> (
    None
):
    observed: dict[str, object] = {}

    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str | None,
        prepared_ref: str,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> SimpleNamespace:
        observed["api_key"] = api_key
        observed["source_archive_bytes"] = source_archive_bytes
        observed["dockerfile_path"] = dockerfile_path
        observed["prepared_ref"] = prepared_ref
        observed["cpu_count"] = cpu_count
        observed["memory_mb"] = memory_mb
        return SimpleNamespace(template_id="tpl_manifest", name=prepared_ref)

    builder = E2BPreparedRuntimeBuilder(
        build_template_from_archive=build_template_from_archive,
    )

    archive_bytes = _build_archive(
        {
            "dari.yml": b"name: support-agent\nharness: pi\nruntime:\n  dockerfile: Dockerfile\n",
            "Dockerfile": b"FROM node:20-bookworm\n",
            "prompts/system.md": b"Hello.\n",
        }
    )
    await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_abc",
            source_archive_bytes=archive_bytes,
            dockerfile_path="Dockerfile",
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="manifest-e2b-key",
            managed_tool_runtimes=("typescript",),
        )
    )

    assert observed["api_key"] == "manifest-e2b-key"
    assert observed["dockerfile_path"] == "Dockerfile.dari-managed"
    assert observed["prepared_ref"] == "dari-abc-manifest-e2b"
    members = _read_archive_members(observed["source_archive_bytes"])
    assert members["Dockerfile"] == b"FROM node:20-bookworm\n"
    assert b"tsx@4.20.6" in members["Dockerfile.dari-managed"]
    assert (
        b"DARI_MANAGED_TYPESCRIPT_RUNTIME_ERROR:" in members["Dockerfile.dari-managed"]
    )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_surfaces_managed_typescript_build_errors() -> (
    None
):
    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str | None,
        prepared_ref: str,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> SimpleNamespace:
        del (
            api_key,
            source_archive_bytes,
            dockerfile_path,
            prepared_ref,
            cpu_count,
            memory_mb,
        )
        raise RuntimeError(
            "build failed\n"
            "DARI_MANAGED_TYPESCRIPT_RUNTIME_ERROR: final runtime image must provide npm to install managed TypeScript tools.\n"
        )

    builder = E2BPreparedRuntimeBuilder(
        build_template_from_archive=build_template_from_archive,
    )

    with pytest.raises(PreparedRuntimeBuildFailure) as exc_info:
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_abc",
                source_archive_bytes=_build_archive(
                    {
                        "dari.yml": b"name: support-agent\nharness: pi\nruntime:\n  dockerfile: Dockerfile\n",
                        "Dockerfile": b"FROM node:20-bookworm\n",
                    }
                ),
                dockerfile_path="Dockerfile",
                provider=ExecutionBackendProvider.E2B,
                provider_api_key="manifest-e2b-key",
                managed_tool_runtimes=("typescript",),
            )
        )

    assert str(exc_info.value) == (
        "DARI_MANAGED_TYPESCRIPT_RUNTIME_ERROR: final runtime image must provide npm to install managed TypeScript tools."
    )


def test_e2b_base_image_uses_node_when_managed_runtime_needs_npm(
    tmp_path: Path,
) -> None:
    (tmp_path / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")

    plain = _build_base_image_template(
        bundle_root=tmp_path,
        managed_tool_runtimes=(),
        install_pi_runtime=False,
        sandbox_runtimes={},
        apt_packages=(),
        setup_script=None,
    )
    typescript = _build_base_image_template(
        bundle_root=tmp_path,
        managed_tool_runtimes=("typescript",),
        install_pi_runtime=False,
        sandbox_runtimes={},
        apt_packages=(),
        setup_script=None,
    )
    pi_runtime = _build_base_image_template(
        bundle_root=tmp_path,
        managed_tool_runtimes=(),
        install_pi_runtime=True,
        sandbox_runtimes={},
        apt_packages=(),
        setup_script=None,
    )

    assert plain._template._base_image == "e2bdev/base:latest"
    assert typescript._template._base_image == "node:20-bookworm"
    assert pi_runtime._template._base_image == "node:20-bookworm"


def test_e2b_base_image_applies_manifest_sandbox_requirements(tmp_path: Path) -> None:
    (tmp_path / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "setup.sh").write_text(
        "#!/usr/bin/env bash\n", encoding="utf-8"
    )

    template = _build_base_image_template(
        bundle_root=tmp_path,
        managed_tool_runtimes=(),
        install_pi_runtime=False,
        sandbox_runtimes={"node": "22", "go": "1.23.4"},
        apt_packages=("ripgrep", "git"),
        setup_script="scripts/setup.sh",
    )

    instructions = template._template._instructions
    assert template._template._base_image == "node:22-bookworm"
    rendered = "\n".join(str(instruction) for instruction in instructions)
    assert "ripgrep" in rendered
    assert "go1.23.4.linux-amd64.tar.gz" in rendered
    assert "/workspace/scripts/setup.sh" in rendered


def test_e2b_managed_base_dockerfile_makes_workspace_writable(
    tmp_path: Path,
) -> None:
    dockerfile = _write_managed_base_dockerfile(
        bundle_root=tmp_path,
        managed_tool_runtimes=(),
        install_pi_runtime=False,
        sandbox_runtimes={},
        apt_packages=(),
        setup_script=None,
    )

    lines = dockerfile.read_text(encoding="utf-8").splitlines()
    assert "RUN chown -R 1001:1001 /workspace && chmod -R u+rwX /workspace" in lines
    assert lines[-1] == "USER user"
    assert lines.index(
        "RUN chown -R 1001:1001 /workspace && chmod -R u+rwX /workspace"
    ) < lines.index("USER user")


def test_e2b_base_image_adds_python_when_node_base_is_required(tmp_path: Path) -> None:
    (tmp_path / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")

    template = _build_base_image_template(
        bundle_root=tmp_path,
        managed_tool_runtimes=("typescript",),
        install_pi_runtime=False,
        sandbox_runtimes={"node": "20", "python": "3.13"},
        apt_packages=(),
        setup_script=None,
    )

    instructions = template._template._instructions
    rendered = "\n".join(str(instruction) for instruction in instructions)
    assert template._template._base_image == "node:20-bookworm"
    assert "uv python install 3.13" in rendered
    assert "ln -sf" in rendered


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_rejects_missing_api_key() -> None:
    builder = E2BPreparedRuntimeBuilder()

    with pytest.raises(PreparedRuntimeBuildPlatformError):
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_abc",
                source_archive_bytes=b"",
                dockerfile_path="Dockerfile",
                provider=ExecutionBackendProvider.E2B,
                provider_api_key="  ",
            )
        )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_delete_looks_up_missing_template_id() -> (
    None
):
    lookup_calls: list[tuple[str, str]] = []
    delete_calls: list[tuple[str, str]] = []

    def lookup_template_id(api_key: str, prepared_ref: str) -> str | None:
        lookup_calls.append((api_key, prepared_ref))
        return "tpl_from_lookup"

    def delete_template(api_key: str, template_id: str) -> None:
        delete_calls.append((api_key, template_id))

    builder = E2BPreparedRuntimeBuilder(
        lookup_template_id=lookup_template_id,
        delete_template=delete_template,
    )

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-abc-manifest-e2b",
            provider_api_key="manifest-e2b-key",
            metadata_json=None,
        )
    )

    assert lookup_calls == [("manifest-e2b-key", "dari-abc-manifest-e2b")]
    assert delete_calls == [("manifest-e2b-key", "tpl_from_lookup")]


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_delete_uses_metadata_template_id() -> None:
    delete_calls: list[tuple[str, str]] = []

    def delete_template(api_key: str, template_id: str) -> None:
        delete_calls.append((api_key, template_id))

    builder = E2BPreparedRuntimeBuilder(delete_template=delete_template)

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-abc-manifest-e2b",
            provider_api_key="manifest-e2b-key",
            metadata_json={"template_id": "tpl_metadata"},
        )
    )

    assert delete_calls == [("manifest-e2b-key", "tpl_metadata")]


def test_build_prepared_runtime_ref_handles_upper_case_and_dots() -> None:
    ref = build_prepared_runtime_ref(
        version_id="ver_9B.22",
        provider=ExecutionBackendProvider.E2B,
    )
    assert ref == "dari-9b-22-manifest-e2b"


def test_archive_fixture_roundtrips(tmp_path: Path) -> None:
    archive_bytes = _build_archive({"Dockerfile": b"FROM alpine"})
    destination = tmp_path / "bundle.tar.gz"
    destination.write_bytes(archive_bytes)
    with tarfile.open(destination) as archive:
        members = [member.name for member in archive.getmembers()]
    assert members == ["Dockerfile"]
