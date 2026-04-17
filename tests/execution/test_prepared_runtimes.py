from __future__ import annotations

import io
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest

from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.e2b import E2BPreparedRuntimeBuilder
from agent_host.execution.runtime import (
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


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_uses_manifest_sandbox_provider_api_key() -> (
    None
):
    observed: dict[str, object] = {}

    async def build_template_from_archive(
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str,
        prepared_ref: str,
    ) -> SimpleNamespace:
        observed["api_key"] = api_key
        observed["source_archive_bytes"] = source_archive_bytes
        observed["dockerfile_path"] = dockerfile_path
        observed["prepared_ref"] = prepared_ref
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
    assert result.provider is ExecutionBackendProvider.E2B
    assert result.prepared_ref == "dari-abc-manifest-e2b"
    assert result.metadata_json == {"template_id": "tpl_manifest"}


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
