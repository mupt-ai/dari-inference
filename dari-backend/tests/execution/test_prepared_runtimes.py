from __future__ import annotations

import io
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest

from agent_host.domain import ExecutionBackendProvider, StorageBindingProvider
import agent_host.execution.sandboxes.e2b.prepared_runtime as prepared_runtime_module
from agent_host.execution.sandboxes.e2b import E2BPreparedRuntimeBuilder
from agent_host.execution.sandboxes.e2b.prepared_runtime import (
    _build_base_image_template,
    _build_managed_pi_runtime_block,
    _build_with_resources,
    _copy_pi_runtime_packages,
    _extract_managed_runtime_error,
    _extract_template_id,
    _install_storage_fuse_command,
    _managed_pi_install_shell,
    _node_image_variant,
    _setup_script_command,
    _write_augmented_dockerfile,
    _write_managed_base_dockerfile,
)
from agent_host.execution.sandboxes.e2b.runtime_config import (
    ResolvedE2BExecutionBackendConfig,
)
from agent_host.execution.runtime import (
    InMemoryPreparedRuntimeBuilder,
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


@pytest.mark.asyncio
async def test_in_memory_prepared_runtime_builder_tracks_results_and_deletes() -> None:
    builder = InMemoryPreparedRuntimeBuilder()
    request = PreparedRuntimeBuildRequest(
        version_id="ver_ABC123",
        source_archive_bytes=b"archive",
        dockerfile_path=None,
        provider=ExecutionBackendProvider.E2B,
        provider_api_key="sk-test",
    )

    result = await builder.build_prepared_runtime(request)

    assert result.prepared_ref == "dari-abc123-manifest-e2b"
    assert result.metadata_json == {
        "template_id": "tpl_ver_ABC123_manifest-e2b",
    }
    assert (
        builder.get_result(
            version_id="ver_ABC123",
            provider=ExecutionBackendProvider.E2B,
        )
        == result
    )
    assert (
        builder.get_result(
            version_id="ver_missing",
            provider=ExecutionBackendProvider.E2B,
        )
        is None
    )

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref=result.prepared_ref,
            provider_api_key="sk-test",
        )
    )
    assert builder.was_deleted(prepared_ref=result.prepared_ref) is True
    assert builder.was_deleted(prepared_ref="missing") is False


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


def test_manifest_sandbox_prepared_runtime_metadata_edge_cases() -> None:
    merged = merge_manifest_sandbox_prepared_runtime_metadata(
        None,
        prepared_runtime=PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="ref",
            metadata_json={"template_id": "tpl_123"},
        ),
    )
    assert merged["agent_host"]["manifest_sandbox_prepared_runtime"] == {
        "provider": "e2b",
        "template_id": "tpl_123",
    }
    original = {"agent_host": "legacy"}
    merged = merge_manifest_sandbox_prepared_runtime_metadata(
        original,
        prepared_runtime=PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="ref",
            metadata_json={"template_id": "tpl_123"},
        ),
    )
    assert original == {"agent_host": "legacy"}
    assert isinstance(merged["agent_host"], dict)

    with pytest.raises(RuntimeError, match="metadata.template_id"):
        merge_manifest_sandbox_prepared_runtime_metadata(
            {},
            prepared_runtime=PreparedRuntimeBuildResult(
                provider=ExecutionBackendProvider.E2B,
                prepared_ref="ref",
                metadata_json={},
            ),
        )

    assert clear_manifest_sandbox_prepared_runtime_metadata(None) == {}
    assert clear_manifest_sandbox_prepared_runtime_metadata({"agent_host": "bad"}) == {
        "agent_host": "bad"
    }
    assert extract_manifest_sandbox_prepared_runtime_metadata(None) is None
    assert (
        extract_manifest_sandbox_prepared_runtime_metadata({"agent_host": "bad"})
        is None
    )
    assert (
        extract_manifest_sandbox_prepared_runtime_metadata({"agent_host": {}}) is None
    )

    invalid_values = [
        {
            "agent_host": {
                "manifest_sandbox_prepared_runtime": "bad",
            }
        },
        {
            "agent_host": {
                "manifest_sandbox_prepared_runtime": {
                    "provider": "",
                    "template_id": "tpl",
                },
            }
        },
        {
            "agent_host": {
                "manifest_sandbox_prepared_runtime": {
                    "provider": "other",
                    "template_id": "tpl",
                },
            }
        },
        {
            "agent_host": {
                "manifest_sandbox_prepared_runtime": {
                    "provider": "e2b",
                    "template_id": "",
                },
            }
        },
    ]
    for value in invalid_values:
        with pytest.raises(RuntimeError):
            extract_manifest_sandbox_prepared_runtime_metadata(value)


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
            "dari.yml": (
                b"name: support-agent\n"
                b"harness: pi\n"
                b"runtime:\n"
                b"  dockerfile: Dockerfile\n"
            ),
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
                        "dari.yml": (
                            b"name: support-agent\n"
                            b"harness: pi\n"
                            b"runtime:\n"
                            b"  dockerfile: Dockerfile\n"
                        ),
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


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_rejects_unsupported_provider() -> None:
    builder = E2BPreparedRuntimeBuilder()

    with pytest.raises(PreparedRuntimeBuildFailure, match="not supported yet"):
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_abc",
                source_archive_bytes=b"",
                dockerfile_path=None,
                provider=ExecutionBackendProvider.MODAL,
                provider_api_key="sk-test",
            )
        )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_requires_template_id() -> None:
    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str | None,
        prepared_ref: str,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> SimpleNamespace:
        del api_key, source_archive_bytes, dockerfile_path, prepared_ref
        del cpu_count, memory_mb
        return SimpleNamespace(template_id=" ")

    builder = E2BPreparedRuntimeBuilder(
        build_template_from_archive=build_template_from_archive,
    )

    with pytest.raises(PreparedRuntimeBuildPlatformError, match="template_id"):
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_abc",
                source_archive_bytes=_build_archive({"Dockerfile": b"FROM alpine\n"}),
                dockerfile_path="Dockerfile",
                provider=ExecutionBackendProvider.E2B,
                provider_api_key="sk-test",
            )
        )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_managed_base_and_sdk_build_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    async def fake_build_with_resources(template, **kwargs):
        calls.append({"template": template, **kwargs})
        return SimpleNamespace(template_id="tpl_sdk")

    monkeypatch.setattr(
        prepared_runtime_module,
        "_build_with_resources",
        fake_build_with_resources,
    )
    builder = E2BPreparedRuntimeBuilder()

    base_result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_abc",
            source_archive_bytes=_build_archive({"setup.sh": b"#!/bin/sh\n"}),
            dockerfile_path=None,
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="sk-test",
            sandbox_runtimes={"python": "3.13"},
            apt_packages=("ripgrep",),
            setup_script="setup.sh",
            storage_fuse_provider=StorageBindingProvider.GCS,
        )
    )
    plain_result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_def",
            source_archive_bytes=_build_archive({"Dockerfile": b"FROM alpine\n"}),
            dockerfile_path="Dockerfile",
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="sk-test",
        )
    )

    assert base_result.metadata_json == {"template_id": "tpl_sdk"}
    assert plain_result.metadata_json == {"template_id": "tpl_sdk"}
    assert calls[0]["cpu_count"] is None
    assert calls[0]["memory_mb"] is None
    assert calls[1]["alias"] == "dari-def-manifest-e2b"


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_copies_pi_runtime_for_managed_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def fake_build_with_resources(template, **kwargs):
        del template, kwargs
        return SimpleNamespace(template_id="tpl_pi")

    monkeypatch.setattr(
        prepared_runtime_module,
        "_build_with_resources",
        fake_build_with_resources,
    )
    monkeypatch.setattr(
        prepared_runtime_module,
        "_copy_pi_runtime_packages",
        lambda bundle_root: calls.append(Path(bundle_root).name),
    )

    builder = E2BPreparedRuntimeBuilder()
    result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_pi",
            source_archive_bytes=_build_archive({"dari.yml": b"name: support-agent\n"}),
            dockerfile_path=None,
            provider=ExecutionBackendProvider.E2B,
            provider_api_key="sk-test",
            install_pi_runtime=True,
        )
    )

    assert result.metadata_json == {"template_id": "tpl_pi"}
    assert calls == ["bundle"]


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_delete_noops_for_other_provider_and_missing_id() -> (
    None
):
    lookup_calls: list[tuple[str, str]] = []
    delete_calls: list[tuple[str, str]] = []

    def lookup_template_id(api_key: str, prepared_ref: str) -> str | None:
        lookup_calls.append((api_key, prepared_ref))
        return None

    def delete_template(api_key: str, template_id: str) -> None:
        delete_calls.append((api_key, template_id))

    builder = E2BPreparedRuntimeBuilder(
        lookup_template_id=lookup_template_id,
        delete_template=delete_template,
    )

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.MODAL,
            prepared_ref="dari-abc-manifest-modal",
            provider_api_key="sk-test",
            metadata_json={"template_id": "tpl_modal"},
        )
    )
    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-abc-manifest-e2b",
            provider_api_key="sk-test",
            metadata_json={},
        )
    )

    assert lookup_calls == [("sk-test", "dari-abc-manifest-e2b")]
    assert delete_calls == []


def test_e2b_prepared_runtime_default_lookup_and_delete_api_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAliasResponse:
        def __init__(self, template_id: str) -> None:
            self.template_id = template_id

    class FakeApiClient:
        def __init__(self, connection, *, require_api_key: bool) -> None:
            self.connection = connection
            self.require_api_key = require_api_key

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback) -> None:
            return None

    lookup_responses = [
        SimpleNamespace(
            status_code=prepared_runtime_module.HTTPStatus.NOT_FOUND,
            parsed=None,
        ),
        SimpleNamespace(
            status_code=prepared_runtime_module.HTTPStatus.OK,
            parsed=FakeAliasResponse("tpl_123"),
        ),
        SimpleNamespace(
            status_code=prepared_runtime_module.HTTPStatus.INTERNAL_SERVER_ERROR,
            parsed=None,
        ),
    ]
    delete_responses = [
        SimpleNamespace(status_code=prepared_runtime_module.HTTPStatus.NO_CONTENT),
        SimpleNamespace(status_code=prepared_runtime_module.HTTPStatus.NOT_FOUND),
        SimpleNamespace(
            status_code=prepared_runtime_module.HTTPStatus.INTERNAL_SERVER_ERROR
        ),
    ]

    def fake_lookup(alias: str, *, client: FakeApiClient):
        assert alias == "runtime-ref"
        assert client.require_api_key is True
        return lookup_responses.pop(0)

    def fake_delete(template_id: str, *, client: FakeApiClient):
        assert template_id == "tpl_123"
        assert client.require_api_key is True
        return delete_responses.pop(0)

    monkeypatch.setattr(
        prepared_runtime_module,
        "TemplateAliasResponse",
        FakeAliasResponse,
    )
    monkeypatch.setattr(prepared_runtime_module, "ApiClient", FakeApiClient)
    monkeypatch.setattr(
        prepared_runtime_module.get_templates_aliases_alias,
        "sync_detailed",
        fake_lookup,
    )
    monkeypatch.setattr(
        prepared_runtime_module.delete_templates_template_id,
        "sync_detailed",
        fake_delete,
    )
    builder = E2BPreparedRuntimeBuilder()

    assert builder._lookup_template_id("sk-test", "runtime-ref") is None
    assert builder._lookup_template_id("sk-test", "runtime-ref") == "tpl_123"
    with pytest.raises(PreparedRuntimeBuildPlatformError, match="alias lookup"):
        builder._lookup_template_id("sk-test", "runtime-ref")

    builder._delete_template("sk-test", "tpl_123")
    builder._delete_template("sk-test", "tpl_123")
    with pytest.raises(PreparedRuntimeBuildPlatformError, match="cleanup"):
        builder._delete_template("sk-test", "tpl_123")


def test_e2b_prepared_runtime_normalizes_build_exceptions() -> None:
    builder = E2BPreparedRuntimeBuilder()

    normalized = builder._normalize_build_exception(
        RuntimeError(
            "DARI_MANAGED_PI_RUNTIME_ERROR: failed to install vendored Pi packages.\nmore"
        )
    )
    assert isinstance(normalized, PreparedRuntimeBuildFailure)
    assert str(normalized) == (
        "DARI_MANAGED_PI_RUNTIME_ERROR: failed to install vendored Pi packages."
    )

    platform = PreparedRuntimeBuildPlatformError("platform")
    assert builder._normalize_build_exception(platform) is platform
    failure = PreparedRuntimeBuildFailure("failure")
    assert builder._normalize_build_exception(failure) is failure
    generic = builder._normalize_build_exception(RuntimeError(""))
    assert isinstance(generic, PreparedRuntimeBuildPlatformError)
    assert str(generic) == "Prepared runtime build failed."


def test_e2b_prepared_runtime_helper_commands_and_metadata(tmp_path: Path) -> None:
    assert _node_image_variant(None) == "20-bookworm"
    assert _node_image_variant("22") == "22-bookworm"
    assert _node_image_variant("20-alpine") == "20-alpine"
    assert _setup_script_command("scripts/setup.sh") == (
        "set -eu; chmod +x /workspace/scripts/setup.sh; /workspace/scripts/setup.sh"
    )
    assert "Pi harness" in _managed_pi_install_shell("/tmp/packages")
    assert "dari-pi-runtime-packages" in _build_managed_pi_runtime_block()
    assert _extract_managed_runtime_error("no managed prefix") is None
    assert _extract_template_id(None) is None
    assert _extract_template_id({"template_id": " "}) is None
    assert _extract_template_id({"template_id": "tpl_123"}) == "tpl_123"
    assert "gcsfuse" in _install_storage_fuse_command(StorageBindingProvider.GCS)

    with pytest.raises(PreparedRuntimeBuildFailure, match="not supported"):
        _install_storage_fuse_command(SimpleNamespace(value="s3"))  # type: ignore[arg-type]

    dockerfile = _write_managed_base_dockerfile(
        bundle_root=tmp_path,
        managed_tool_runtimes=("typescript",),
        install_pi_runtime=True,
        sandbox_runtimes={"python": "3.13"},
        apt_packages=("ripgrep",),
        setup_script="scripts/setup.sh",
        storage_fuse_provider=StorageBindingProvider.GCS,
    )
    contents = dockerfile.read_text(encoding="utf-8")
    assert "ripgrep" in contents
    assert "uv python install 3.13" in contents
    assert "gcsfuse" in contents
    assert "npm install --ignore-scripts" in contents


def test_e2b_augmented_dockerfile_adds_pi_and_fuse_blocks(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text("FROM node:20-bookworm", encoding="utf-8")

    augmented = _write_augmented_dockerfile(
        bundle_root=tmp_path,
        dockerfile_path="Dockerfile",
        managed_tool_runtimes=(),
        install_pi_runtime=True,
        storage_fuse_provider=StorageBindingProvider.GCS,
    )

    contents = (tmp_path / augmented).read_text(encoding="utf-8")
    assert contents.startswith("FROM node:20-bookworm\n")
    assert "COPY .dari/pi-runtime-packages" in contents
    assert "gcsfuse" in contents


def test_e2b_copy_pi_runtime_packages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_source = tmp_path / "packages"
    package_source.mkdir()
    (package_source / "pi-agent-core.tgz").write_bytes(b"core")
    monkeypatch.setattr(
        prepared_runtime_module,
        "_PI_RUNTIME_PACKAGES_SOURCE_DIR",
        package_source,
    )
    bundle_root = tmp_path / "bundle"
    bundle_root.mkdir()

    _copy_pi_runtime_packages(bundle_root)

    copied = bundle_root / ".dari" / "pi-runtime-packages" / "pi-agent-core.tgz"
    assert copied.read_bytes() == b"core"

    empty_source = tmp_path / "empty"
    empty_source.mkdir()
    monkeypatch.setattr(
        prepared_runtime_module,
        "_PI_RUNTIME_PACKAGES_SOURCE_DIR",
        empty_source,
    )
    with pytest.raises(PreparedRuntimeBuildPlatformError, match="tarballs are missing"):
        _copy_pi_runtime_packages(bundle_root)


@pytest.mark.asyncio
async def test_e2b_build_with_resources_forwards_only_set_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    async def build(template, **kwargs):
        calls.append({"template": template, **kwargs})
        return SimpleNamespace(template_id="tpl")

    monkeypatch.setattr(prepared_runtime_module.AsyncTemplate, "build", build)
    template = object()

    await _build_with_resources(
        template,
        alias="alias-both",
        api_key="sk",
        cpu_count=2,
        memory_mb=4096,
    )
    await _build_with_resources(
        template,
        alias="alias-cpu",
        api_key="sk",
        cpu_count=2,
        memory_mb=None,
    )
    await _build_with_resources(
        template,
        alias="alias-memory",
        api_key="sk",
        cpu_count=None,
        memory_mb=4096,
    )
    await _build_with_resources(
        template,
        alias="alias-none",
        api_key="sk",
        cpu_count=None,
        memory_mb=None,
    )

    assert calls == [
        {
            "template": template,
            "alias": "alias-both",
            "api_key": "sk",
            "cpu_count": 2,
            "memory_mb": 4096,
        },
        {
            "template": template,
            "alias": "alias-cpu",
            "api_key": "sk",
            "cpu_count": 2,
        },
        {
            "template": template,
            "alias": "alias-memory",
            "api_key": "sk",
            "memory_mb": 4096,
        },
        {"template": template, "alias": "alias-none", "api_key": "sk"},
    ]


def test_resolved_e2b_runtime_config_requires_api_key() -> None:
    assert ResolvedE2BExecutionBackendConfig(api_key="sk-test").api_key == "sk-test"
    with pytest.raises(ValueError, match="api_key"):
        ResolvedE2BExecutionBackendConfig(api_key="")
