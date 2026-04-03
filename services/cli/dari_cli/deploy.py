"""Checkout packaging and deploy request preparation for the Dari CLI."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .manifest import AgentManifest, load_manifest

EXCLUDED_DIRECTORY_NAMES = {
    ".git",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "node_modules",
}
EXCLUDED_FILE_NAMES = {".DS_Store"}


@dataclass(frozen=True)
class SourceBundle:
    """Packaged checkout content plus metadata used for publishing."""

    content: bytes
    sha256: str
    size_bytes: int
    file_count: int
    metadata: Mapping[str, str] | None = None

    def to_payload(self) -> dict[str, Any]:
        """Render the source bundle as a publish payload."""
        payload: dict[str, Any] = {
            "type": "upload",
            "format": "tar.gz",
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "file_count": self.file_count,
            "bundle_base64": base64.b64encode(self.content).decode("ascii"),
        }
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


@dataclass(frozen=True)
class PreparedDeployRequest:
    """The endpoint and JSON body for a publish request."""

    endpoint: str
    payload: Mapping[str, Any]


class DariApiError(RuntimeError):
    """Raised when the Dari API rejects a publish request."""


@dataclass(frozen=True)
class DariApiClient:
    """Small HTTP client for the Dari publish endpoints."""

    api_url: str
    api_key: str
    opener: Callable[..., Any] = urlopen

    def deploy_checkout(
        self,
        repo_root: str | Path,
        *,
        agent_id: str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Package the checkout and submit it through the configured client."""
        return deploy_checkout(
            repo_root,
            api_url=self.api_url,
            api_key=self.api_key,
            agent_id=agent_id,
            environ=environ,
            opener=self.opener,
        )


def collect_source_metadata(
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Collect optional source metadata from the current environment."""
    values = os.environ if environ is None else environ
    metadata: dict[str, str] = {}

    commit_sha = values.get("GITHUB_SHA")
    if commit_sha:
        metadata["commit_sha"] = commit_sha

    github_run_id = values.get("GITHUB_RUN_ID")
    if github_run_id:
        metadata["github_run_id"] = github_run_id

    return metadata


def build_publish_endpoint(agent_id: str | None = None) -> str:
    """Return the publish endpoint for a new agent or an existing one."""
    if agent_id:
        return f"/v1/agents/{agent_id}/versions"
    return "/v1/agents"


def build_source_bundle(
    repo_root: str | Path,
    *,
    metadata: Mapping[str, str] | None = None,
) -> SourceBundle:
    """Create a deterministic source bundle for the checkout."""
    resolved_root = Path(repo_root).resolve()
    file_paths = list(_iter_checkout_files(resolved_root))

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
        for file_path in file_paths:
            relative_path = file_path.relative_to(resolved_root)
            tar_info = archive.gettarinfo(
                str(file_path),
                arcname=relative_path.as_posix(),
            )
            tar_info.uid = 0
            tar_info.gid = 0
            tar_info.uname = ""
            tar_info.gname = ""
            tar_info.mtime = 0

            with file_path.open("rb") as handle:
                archive.addfile(tar_info, handle)

    content = buffer.getvalue()
    return SourceBundle(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        file_count=len(file_paths),
        metadata=metadata,
    )


def prepare_deploy_request(
    repo_root: str | Path,
    *,
    agent_id: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> PreparedDeployRequest:
    """Build the endpoint and JSON payload for a deploy request."""
    manifest = load_manifest(repo_root)
    source_metadata = collect_source_metadata(environ)
    bundle = build_source_bundle(
        repo_root,
        metadata=source_metadata or None,
    )
    return PreparedDeployRequest(
        endpoint=build_publish_endpoint(agent_id),
        payload=_build_publish_payload(manifest, bundle, agent_id=agent_id),
    )


def deploy_checkout(
    repo_root: str | Path,
    *,
    api_url: str,
    api_key: str,
    agent_id: str | None = None,
    environ: Mapping[str, str] | None = None,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, Any]:
    """Package the checkout and submit the publish request."""
    prepared = prepare_deploy_request(
        repo_root,
        agent_id=agent_id,
        environ=environ,
    )
    request = Request(
        url=f"{api_url.rstrip('/')}{prepared.endpoint}",
        data=json.dumps(prepared.payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with opener(request) as response:
            response_body = response.read().decode("utf-8")
    except HTTPError as exc:
        error_body = exc.read().decode("utf-8")
        raise DariApiError(
            f"Dari API request failed with {exc.code}: {error_body}"
        ) from exc

    if not response_body:
        return {}
    return json.loads(response_body)


def _build_publish_payload(
    manifest: AgentManifest,
    bundle: SourceBundle,
    *,
    agent_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "manifest": manifest.to_dict(),
        "source": bundle.to_payload(),
    }
    if agent_id is None:
        payload["name"] = manifest.name
    return payload


def _iter_checkout_files(repo_root: Path) -> list[Path]:
    paths: list[Path] = []
    for current_root, directory_names, file_names in os.walk(repo_root):
        directory_names[:] = sorted(
            name for name in directory_names if name not in EXCLUDED_DIRECTORY_NAMES
        )

        root_path = Path(current_root)
        for file_name in sorted(file_names):
            if file_name in EXCLUDED_FILE_NAMES:
                continue
            paths.append(root_path / file_name)
    return paths
