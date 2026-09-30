#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "huggingface-hub==1.24.0",
#   "modal==1.5.2",
# ]
# ///
"""Upload a frozen GRPO adapter privately to HF and deploy its Modal service."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

from huggingface_hub import (
    CommitOperationAdd,
    CommitOperationDelete,
    HfApi,
    get_token,
    snapshot_download,
)
from huggingface_hub.errors import RepositoryNotFoundError

from deployment_config import (
    UPLOAD_FILES,
    ArtifactIdentity,
    DeploymentConfig,
    canonical_json_sha256,
    load_deployment_config,
    sha256_file,
    validate_checkpoint,
)

DEPLOY_CONFIG_ENV = "GRPO_MODAL_DEPLOY_CONFIG_JSON"
ALLOWED_HF_METADATA_FILES = {".gitattributes", "README.md"}
MODAL_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9.-]+\.modal\.run")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate a frozen GRPO adapter, upload exactly its two inference files "
            "to a private Hugging Face repo, and deploy the immutable revision to Modal."
        )
    )
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate local inputs and print the plan without external calls",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm private HF upload and Modal deployment",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = load_deployment_config(args.config.resolve())
    checkpoint = args.checkpoint.resolve()
    identity = validate_checkpoint(checkpoint, config)
    plan = plan_manifest(config, identity, checkpoint, args.config.resolve())
    if args.dry_run:
        print(json.dumps({"dryRun": True, "plan": plan}, indent=2))
        return 0
    if not args.yes:
        raise RuntimeError("live deployment requires --yes")
    if args.manifest.exists():
        raise RuntimeError(f"refusing to overwrite existing manifest: {args.manifest}")

    modal_binary = require_modal_resources(config)
    token = require_hugging_face_token()
    api = HfApi(token=token, library_name="dari-grpo-modal-deployer")
    whoami = api.whoami()
    manifest = {
        **plan,
        "state": "uploading_hugging_face",
        "huggingFaceIdentity": whoami.get("name") or whoami.get("fullname"),
    }
    write_json_atomic(args.manifest, manifest)

    hf_revision, adapter_dir = upload_and_resolve_adapter(
        api,
        token,
        config,
        checkpoint,
        identity,
    )
    verify_resolved_adapter(adapter_dir, identity)
    runtime_payload = config.runtime_payload(adapter_dir, hf_revision)
    manifest.update(
        {
            "state": "deploying_modal",
            "huggingFace": {
                "repoId": config.hugging_face.repo_id,
                "private": True,
                "revision": hf_revision,
                "files": list(UPLOAD_FILES),
                "resolvedAdapterDirectory": str(adapter_dir),
            },
        }
    )
    write_json_atomic(args.manifest, manifest)

    server_path = Path(__file__).with_name("modal_openai_server.py").resolve()
    endpoint, deployment_log = deploy_modal(
        modal_binary,
        server_path,
        config,
        runtime_payload,
    )
    manifest.update(
        {
            "state": "deployed",
            "completedAt": utc_now(),
            "modal": {
                "appName": config.modal.app_name,
                "environment": config.modal.environment,
                "apiSecretName": config.modal.api_secret_name,
                "modelCacheVolume": config.modal.model_cache_volume,
                "modelCacheEnvironment": (
                    config.modal.model_cache_environment or config.modal.environment
                ),
                "endpoint": f"{endpoint}/v1",
                "servedModel": config.service.served_model,
                "gpu": config.modal.gpu,
                "gpuAutoscaling": {
                    "minContainers": config.modal.gpu_min_containers,
                    "maxContainers": config.modal.gpu_max_containers,
                    "scaledownWindowSeconds": config.modal.gpu_scaledown_window_seconds,
                },
                "gatewayAutoscaling": {
                    "minContainers": config.modal.gateway_min_containers,
                    "maxContainers": config.modal.gateway_max_containers,
                    "scaledownWindowSeconds": (
                        config.modal.gateway_scaledown_window_seconds
                    ),
                },
                "authenticationBeforeGpu": True,
                "deploymentLogTail": deployment_log[-20:],
            },
        }
    )
    write_json_atomic(args.manifest, manifest)
    print(json.dumps(manifest, indent=2))
    return 0


def plan_manifest(
    config: DeploymentConfig,
    identity: ArtifactIdentity,
    checkpoint: Path,
    config_path: Path,
) -> dict[str, Any]:
    config_value = asdict(config)
    return {
        "schemaVersion": 1,
        "kind": "grpo_hf_modal_deployment",
        "state": "validated_local",
        "startedAt": utc_now(),
        "configPath": str(config_path),
        "configSha256": sha256_file(config_path),
        "normalizedConfigSha256": canonical_json_sha256(config_value),
        "checkpointPath": str(checkpoint),
        "artifact": {
            "adapterSha256": identity.adapter_sha256,
            "adapterConfigSha256": identity.adapter_config_sha256,
            "adapterSizeBytes": identity.adapter_size_bytes,
            "adapterConfigSizeBytes": identity.adapter_config_size_bytes,
            "targetModules": list(identity.target_modules),
            "baseModel": config.artifact.base_model,
            "baseRevision": config.artifact.base_revision,
            "loraRank": config.artifact.lora_rank,
            "loraAlpha": config.artifact.lora_alpha,
            "uploadFiles": list(UPLOAD_FILES),
            "trainingStateUploaded": False,
        },
        "plannedHuggingFace": {
            "repoId": config.hugging_face.repo_id,
            "privateRequired": True,
            "allowOverwrite": config.hugging_face.allow_overwrite,
        },
        "plannedModal": {
            "appName": config.modal.app_name,
            "environment": config.modal.environment,
            "servedModel": config.service.served_model,
            "gpu": config.modal.gpu,
            "gpuMinContainers": config.modal.gpu_min_containers,
            "gpuMaxContainers": config.modal.gpu_max_containers,
        },
    }


def require_hugging_face_token() -> str:
    token = get_token()
    if not token:
        raise RuntimeError(
            "Hugging Face authentication is missing; run `uvx hf auth login --force`"
        )
    return token


def upload_and_resolve_adapter(
    api: HfApi,
    token: str,
    config: DeploymentConfig,
    checkpoint: Path,
    identity: ArtifactIdentity,
) -> tuple[str, Path]:
    repo_id = config.hugging_face.repo_id
    try:
        info = api.repo_info(repo_id, repo_type="model")
    except RepositoryNotFoundError:
        api.create_repo(repo_id, repo_type="model", private=True, exist_ok=False)
        info = api.repo_info(repo_id, repo_type="model")
    if not info.private:
        raise RuntimeError(f"Hugging Face repo must be private: {repo_id}")

    existing_files = set(api.list_repo_files(repo_id, repo_type="model"))
    unexpected = existing_files - set(UPLOAD_FILES) - ALLOWED_HF_METADATA_FILES
    if unexpected and not config.hugging_face.allow_overwrite:
        raise RuntimeError(
            f"Hugging Face repo contains unexpected files: {sorted(unexpected)}"
        )

    existing_matches = False
    if set(UPLOAD_FILES).issubset(existing_files):
        existing_dir = resolve_hf_revision(repo_id, info.sha, token)
        existing_matches = (
            sha256_file(existing_dir / "adapter_model.safetensors")
            == identity.adapter_sha256
            and sha256_file(existing_dir / "adapter_config.json")
            == identity.adapter_config_sha256
        )
        if not existing_matches and not config.hugging_face.allow_overwrite:
            raise RuntimeError(
                "Hugging Face repo already contains a different adapter and "
                "huggingFace.allowOverwrite is false"
            )
    elif (
        existing_files - ALLOWED_HF_METADATA_FILES
        and not config.hugging_face.allow_overwrite
    ):
        raise RuntimeError(
            "Hugging Face repo contains a partial adapter and "
            "huggingFace.allowOverwrite is false"
        )

    if existing_matches and not unexpected:
        revision = info.sha
    else:
        operations = [
            CommitOperationAdd(
                path_in_repo=name,
                path_or_fileobj=checkpoint / name,
            )
            for name in UPLOAD_FILES
        ]
        operations.extend(
            CommitOperationDelete(path_in_repo=name) for name in sorted(unexpected)
        )
        commit = api.create_commit(
            repo_id,
            repo_type="model",
            commit_message=config.hugging_face.commit_message,
            parent_commit=info.sha if existing_files else None,
            operations=operations,
        )
        revision = commit.oid
    final_info = api.repo_info(repo_id, repo_type="model", revision=revision)
    if not final_info.private:
        raise RuntimeError(f"Hugging Face repo became public unexpectedly: {repo_id}")
    adapter_dir = resolve_hf_revision(repo_id, revision, token)
    return revision, adapter_dir


def resolve_hf_revision(repo_id: str, revision: str, token: str) -> Path:
    resolved = snapshot_download(
        repo_id,
        repo_type="model",
        revision=revision,
        token=token,
        allow_patterns=list(UPLOAD_FILES),
    )
    if not isinstance(resolved, str):
        raise RuntimeError(
            "Hugging Face snapshot download returned an unexpected result"
        )
    return Path(resolved).resolve()


def verify_resolved_adapter(adapter_dir: Path, identity: ArtifactIdentity) -> None:
    files = {path.name for path in adapter_dir.iterdir() if path.is_file()}
    if not set(UPLOAD_FILES).issubset(files):
        raise RuntimeError(
            f"resolved HF revision is missing adapter files: {sorted(files)}"
        )
    if (
        sha256_file(adapter_dir / "adapter_model.safetensors")
        != identity.adapter_sha256
    ):
        raise RuntimeError(
            "resolved HF adapter SHA-256 does not match local checkpoint"
        )
    if (
        sha256_file(adapter_dir / "adapter_config.json")
        != identity.adapter_config_sha256
    ):
        raise RuntimeError("resolved HF adapter config does not match local checkpoint")


def require_modal_resources(config: DeploymentConfig) -> str:
    modal_path = Path(sys.executable).with_name("modal")
    if not modal_path.is_file():
        raise RuntimeError(
            "pinned Modal CLI is unavailable in the deployment environment"
        )
    modal_binary = str(modal_path)
    secrets = modal_json(modal_binary, "secret", "list", config.modal.environment)
    if config.modal.api_secret_name not in resource_names(secrets):
        raise RuntimeError(
            f"Modal secret does not exist: {config.modal.api_secret_name}"
        )
    volumes = modal_json(
        modal_binary,
        "volume",
        "list",
        config.modal.model_cache_environment or config.modal.environment,
    )
    if config.modal.model_cache_volume not in resource_names(volumes):
        raise RuntimeError(
            f"Modal volume does not exist: {config.modal.model_cache_volume}"
        )
    return modal_binary


def modal_json(
    modal_binary: str,
    resource: str,
    operation: str,
    environment: str,
) -> Any:
    result = subprocess.run(
        [modal_binary, resource, operation, "--json", "-e", environment],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Modal {resource} {operation} failed: {result.stderr.strip()}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Modal {resource} list returned invalid JSON") from error


def resource_names(value: Any) -> set[str]:
    if not isinstance(value, list):
        raise RuntimeError("Modal resource list must be an array")
    names = set()
    for item in value:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.add(item["name"])
    return names


def deploy_modal(
    modal_binary: str,
    server_path: Path,
    config: DeploymentConfig,
    runtime_payload: dict[str, Any],
) -> tuple[str, list[str]]:
    environment = os.environ.copy()
    environment[DEPLOY_CONFIG_ENV] = json.dumps(
        runtime_payload,
        sort_keys=True,
        separators=(",", ":"),
    )
    command = [
        modal_binary,
        "deploy",
        str(server_path),
        "--name",
        config.modal.app_name,
        "--strategy",
        "recreate",
        "-e",
        config.modal.environment,
    ]
    process = subprocess.Popen(
        command,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if process.stdout is None:
        raise RuntimeError("Modal deploy did not expose output")
    lines = []
    for line in process.stdout:
        print(line, end="", flush=True)
        lines.append(line.rstrip())
    return_code = process.wait()
    if return_code != 0:
        raise RuntimeError(f"Modal deploy failed with exit code {return_code}")
    urls = MODAL_URL_PATTERN.findall("\n".join(lines))
    if not urls:
        raise RuntimeError("Modal deploy output did not include a web endpoint")
    return urls[-1].rstrip("/"), lines


def write_json_atomic(path: Path, value: Any) -> None:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=f".{path.name}.",
        delete=False,
    ) as output:
        json.dump(value, output, indent=2)
        output.write("\n")
        temporary = Path(output.name)
    temporary.replace(path)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
