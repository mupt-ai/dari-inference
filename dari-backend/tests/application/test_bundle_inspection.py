from __future__ import annotations

from io import BytesIO
from pathlib import Path
import tarfile
from typing import Any

import pytest
import yaml

from agent_host.application.bundle_inspection import (
    load_bundle_details_from_archive_path,
    load_bundle_details_from_directory,
    load_bundle_details_from_manifest_text,
    load_bundle_from_directory,
)
from agent_host.application.errors import ManifestValidationError


def _write_bundle(root: Path, manifest: dict[str, Any]) -> None:
    (root / "dari.yml").write_text(
        yaml.safe_dump(manifest, sort_keys=False),
        encoding="utf-8",
    )


def _manifest(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": "support-agent"}
    payload.update(overrides)
    return payload


def test_load_bundle_from_directory_defaults_to_flue(tmp_path: Path) -> None:
    _write_bundle(tmp_path, _manifest())

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.name == "support-agent"
    assert loaded.harness is not None
    assert loaded.harness.kind == "flue"
    assert loaded.harness.flue is None
    assert loaded.instructions is None
    assert loaded.llm is None
    assert loaded.built_in_tools == ()
    assert loaded.custom_tools == ()
    assert loaded.skills == ()
    assert loaded.extensions == ()


@pytest.mark.parametrize(
    "manifest, expected",
    [
        (_manifest(harness="flue"), "harness: unsupported field"),
        (
            _manifest(
                harness={
                    "kind": "flue",
                    "protocol": "dari-runtime-v1",
                    "flue": {"agent": "chat"},
                },
            ),
            "harness: unsupported field",
        ),
        (_manifest(flue={"agent": "chat"}), "flue: unsupported field"),
    ],
)
def test_load_bundle_from_directory_rejects_explicit_flue_harness_config(
    tmp_path: Path,
    manifest: dict[str, Any],
    expected: str,
) -> None:
    _write_bundle(tmp_path, manifest)

    with pytest.raises(ManifestValidationError, match=expected):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_accepts_runtime_sandbox_env_and_secrets(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        _manifest(
            sandbox={
                "env": {"NODE_ENV": "production"},
                "secrets": ["OPENROUTER_API_KEY"],
            },
        ),
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.env == {"NODE_ENV": "production"}
    assert loaded.sandbox.secrets == ("OPENROUTER_API_KEY",)


@pytest.mark.parametrize(
    "field, value",
    [
        ("provider", "e2b"),
        ("provider_api_key_secret", "E2B_API_KEY"),
        ("dockerfile", "Dockerfile"),
        ("resources", {"cpu": 2}),
        ("runtimes", {"node": "22"}),
        ("packages", {"apt": ["git"]}),
        ("setup", {"script": "setup.sh"}),
        ("internet_access", True),
        ("storage_mount_path", "/workspace"),
        ("storage_binding", "workspace"),
    ],
)
def test_load_bundle_from_directory_rejects_ignored_sandbox_fields(
    tmp_path: Path,
    field: str,
    value: Any,
) -> None:
    _write_bundle(tmp_path, _manifest(sandbox={field: value}))

    with pytest.raises(
        ManifestValidationError, match=f"sandbox.{field}: unsupported field"
    ):
        load_bundle_from_directory(tmp_path)


@pytest.mark.parametrize(
    "field",
    [
        "built_in_tools",
        "custom_tools",
        "extensions",
        "instructions",
        "llm",
        "model_backend",
        "routing",
        "skills",
    ],
)
def test_load_bundle_from_directory_rejects_dari_agent_fields(
    tmp_path: Path,
    field: str,
) -> None:
    values: dict[str, Any] = {
        "built_in_tools": [],
        "custom_tools": [],
        "extensions": [],
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "model_backend": {"router_id": "rtr_123"},
        "routing": {"router_id": "rtr_123"},
        "skills": [],
    }
    _write_bundle(tmp_path, _manifest(**{field: values[field]}))

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert f"{field}: unsupported field" in str(excinfo.value)


def test_load_bundle_from_directory_rejects_unknown_top_level_fields(
    tmp_path: Path,
) -> None:
    _write_bundle(tmp_path, _manifest(tools=[]))

    with pytest.raises(ManifestValidationError, match="tools: unsupported field"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_details_rejects_invalid_sandbox_block(tmp_path: Path) -> None:
    _write_bundle(tmp_path, _manifest(sandbox={"env": [], "secrets": {}}))

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_details_from_directory(tmp_path)

    message = str(excinfo.value)
    assert "sandbox.env: expected a mapping" in message
    assert "sandbox.secrets: expected a list of secret names" in message


def test_load_bundle_details_rejects_invalid_sandbox_entries(tmp_path: Path) -> None:
    _write_bundle(
        tmp_path,
        _manifest(
            sandbox={
                "env": {1: "numeric-key", "GOOD_NAME": 7},
                "secrets": ["OPENROUTER_API_KEY", "OPENROUTER_API_KEY"],
            },
        ),
    )

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_details_from_directory(tmp_path)

    message = str(excinfo.value)
    assert "sandbox.env: expected string keys" in message
    assert "sandbox.env.GOOD_NAME: expected a string value" in message
    assert "sandbox.secrets[1]: duplicate secret name" in message


@pytest.mark.parametrize(
    "raw_text, expected",
    [
        ("name: [", "invalid YAML"),
        ("[]", "must be a top-level mapping"),
        ("", "name: field is required"),
    ],
)
def test_load_bundle_details_from_manifest_text_rejects_invalid_yaml_shapes(
    raw_text: str,
    expected: str,
) -> None:
    with pytest.raises(ManifestValidationError, match=expected):
        load_bundle_details_from_manifest_text(
            raw_text,
            Path("dari.yml"),
            repo_root=Path("."),
        )


def test_load_bundle_details_from_directory_rejects_missing_manifest(
    tmp_path: Path,
) -> None:
    with pytest.raises(ManifestValidationError, match="missing repo-root dari.yml"):
        load_bundle_details_from_directory(tmp_path)


@pytest.mark.parametrize("manifest_member_name", ["dari.yml", "./dari.yml"])
def test_load_bundle_details_from_archive_path_reads_only_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest_member_name: str,
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        manifest_payload = yaml.safe_dump(_manifest(), sort_keys=False).encode()
        manifest = tarfile.TarInfo(manifest_member_name)
        manifest.size = len(manifest_payload)
        archive.addfile(manifest, BytesIO(manifest_payload))

        for path, payload in {
            "dist/server.mjs": b"export {};\n",
            "node_modules/runtime/index.js": b"export {};\n",
        }.items():
            info = tarfile.TarInfo(path)
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))
        link = tarfile.TarInfo("node_modules/.bin/runtime")
        link.type = tarfile.SYMTYPE
        link.linkname = "../runtime/index.js"
        archive.addfile(link)

    extracted: list[str] = []
    original_extractfile = tarfile.TarFile.extractfile

    def tracking_extractfile(
        self: tarfile.TarFile,
        member: str | tarfile.TarInfo,
    ) -> Any:
        extracted.append(member.name if isinstance(member, tarfile.TarInfo) else member)
        return original_extractfile(self, member)

    monkeypatch.setattr(tarfile.TarFile, "extractfile", tracking_extractfile)

    loaded = load_bundle_details_from_archive_path(archive_path)

    assert loaded.manifest.name == "support-agent"
    assert extracted == [manifest_member_name]


@pytest.mark.parametrize(
    "member_name, link_name, expected",
    [
        ("../dari.yml", None, "Invalid archive member path"),
        (".", None, "Invalid archive member path"),
        ("node_modules/.bin/tool", "../../../outside", "points outside"),
        ("node_modules/.bin/tool", "/outside", "points outside"),
        ("node_modules/.bin/tool", "", "points outside"),
        ("fifo", None, "must be a regular file or directory"),
    ],
)
def test_load_bundle_details_from_archive_path_rejects_unsafe_members(
    tmp_path: Path,
    member_name: str,
    link_name: str | None,
    expected: str,
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        if link_name is None and member_name == "fifo":
            info = tarfile.TarInfo(member_name)
            info.type = tarfile.FIFOTYPE
            archive.addfile(info)
        elif link_name is None and member_name == ".":
            info = tarfile.TarInfo(member_name)
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
        elif link_name is not None:
            info = tarfile.TarInfo(member_name)
            info.type = tarfile.SYMTYPE
            info.linkname = link_name
            archive.addfile(info)
        else:
            payload = b"name: support-agent\n"
            info = tarfile.TarInfo(member_name)
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))

    with pytest.raises(ManifestValidationError, match=expected):
        load_bundle_details_from_archive_path(archive_path)


@pytest.mark.parametrize(
    "members, expected",
    [
        ([], "missing repo-root dari.yml"),
        (["dari.yml", "dari.yml"], "duplicate dari.yml"),
    ],
)
def test_load_bundle_details_from_archive_path_rejects_missing_or_duplicate_manifest(
    tmp_path: Path,
    members: list[str],
    expected: str,
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        for member in members:
            payload = b"name: support-agent\n"
            info = tarfile.TarInfo(member)
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))

    with pytest.raises(ManifestValidationError, match=expected):
        load_bundle_details_from_archive_path(archive_path)


def test_load_bundle_details_from_archive_path_rejects_manifest_without_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = b"name: support-agent\n"
        info = tarfile.TarInfo("dari.yml")
        info.size = len(payload)
        archive.addfile(info, BytesIO(payload))

    def missing_payload(
        self: tarfile.TarFile,
        member: str | tarfile.TarInfo,
    ) -> None:
        del self, member
        return None

    monkeypatch.setattr(tarfile.TarFile, "extractfile", missing_payload)

    with pytest.raises(ManifestValidationError, match="had no file payload"):
        load_bundle_details_from_archive_path(archive_path)
