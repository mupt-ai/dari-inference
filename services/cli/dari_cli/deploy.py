"""Checkout packaging and deploy request preparation for the Dari CLI."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Mapping
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .manifest import AgentManifest, load_manifest

DEPLOY_STATE_DIRNAME = ".dari"
DEPLOY_STATE_FILENAME = "deploy-state.json"
DEPLOY_STATE_SCHEMA_VERSION = 1
DEPLOY_STATE_KEY = "agents"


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
    from agent_host.execution import build_source_snapshot_archive

    resolved_root = Path(repo_root).resolve()
    with NamedTemporaryFile(suffix=".tar.gz") as archive_file:
        built_archive = build_source_snapshot_archive(
            resolved_root,
            Path(archive_file.name),
        )
        content = Path(archive_file.name).read_bytes()
    return SourceBundle(
        content=content,
        sha256=built_archive.archive_sha256,
        size_bytes=built_archive.size_bytes,
        file_count=len(built_archive.included_paths),
        metadata=metadata,
    )


def prepare_deploy_request(
    repo_root: str | Path,
    *,
    agent_id: str | None = None,
    api_url: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> PreparedDeployRequest:
    """Build the endpoint and JSON payload for a deploy request."""
    resolved_agent_id = _resolve_agent_id(
        repo_root,
        agent_id=agent_id,
        api_url=api_url,
    )
    manifest = load_manifest(repo_root)
    source_metadata = collect_source_metadata(environ)
    bundle = build_source_bundle(
        repo_root,
        metadata=source_metadata or None,
    )
    return PreparedDeployRequest(
        endpoint=build_publish_endpoint(resolved_agent_id),
        payload=_build_publish_payload(
            manifest,
            bundle,
            agent_id=resolved_agent_id,
        ),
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
    resolved_repo_root = Path(repo_root).resolve()
    prepared = prepare_deploy_request(
        resolved_repo_root,
        agent_id=agent_id,
        api_url=api_url,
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
    response_json = json.loads(response_body)
    _persist_agent_id_if_present(
        resolved_repo_root,
        api_url=api_url,
        response_payload=response_json,
    )
    return response_json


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


def _resolve_agent_id(
    repo_root: str | Path,
    *,
    agent_id: str | None,
    api_url: str | None,
) -> str | None:
    if agent_id:
        return agent_id
    if not api_url:
        return None
    state = _load_deploy_state(Path(repo_root).resolve())
    return state.get(_normalize_api_url(api_url))


def _persist_agent_id_if_present(
    repo_root: Path,
    *,
    api_url: str,
    response_payload: Mapping[str, Any],
) -> None:
    raw_agent_id = response_payload.get("agent_id", response_payload.get("id"))
    if not isinstance(raw_agent_id, str):
        return
    agent_id = raw_agent_id.strip()
    if not agent_id:
        return
    _save_deploy_state(
        repo_root,
        api_url=api_url,
        agent_id=agent_id,
    )


def _load_deploy_state(repo_root: Path) -> dict[str, str]:
    path = _deploy_state_path(repo_root)
    if not path.exists():
        return {}

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Deploy state file must contain an object: {path}")
    version = payload.get("version")
    if version != DEPLOY_STATE_SCHEMA_VERSION:
        raise ValueError(f"Unsupported deploy state schema version in {path}")
    raw_agents = payload.get(DEPLOY_STATE_KEY, {})
    if not isinstance(raw_agents, dict):
        raise ValueError(f"Deploy state agents map must be an object: {path}")

    agents: dict[str, str] = {}
    for raw_api_url, raw_agent_id in raw_agents.items():
        if not isinstance(raw_api_url, str) or not isinstance(raw_agent_id, str):
            raise ValueError(f"Deploy state entries must be string pairs: {path}")
        normalized_api_url = _normalize_api_url(raw_api_url)
        agent_id = raw_agent_id.strip()
        if normalized_api_url and agent_id:
            agents[normalized_api_url] = agent_id
    return agents


def _save_deploy_state(
    repo_root: Path,
    *,
    api_url: str,
    agent_id: str,
) -> None:
    normalized_api_url = _normalize_api_url(api_url)
    state = _load_deploy_state(repo_root)
    state[normalized_api_url] = agent_id

    path = _deploy_state_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": DEPLOY_STATE_SCHEMA_VERSION,
                DEPLOY_STATE_KEY: state,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def _deploy_state_path(repo_root: Path) -> Path:
    return repo_root / DEPLOY_STATE_DIRNAME / DEPLOY_STATE_FILENAME


def _normalize_api_url(api_url: str) -> str:
    return api_url.rstrip("/")
