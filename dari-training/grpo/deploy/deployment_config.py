"""Validated configuration and artifact checks for GRPO OpenAI deployments."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

UPLOAD_FILES = ("adapter_config.json", "adapter_model.safetensors")
# The control plane permits 100 enabled models and seven thinking levels.
MAX_ROUTER_ACTIONS = 700
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_REPO_ID_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$"
)
_RESOURCE_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


@dataclass(frozen=True)
class ArtifactConfig:
    expected_adapter_sha256: str
    base_model: str
    base_revision: str
    lora_rank: int
    lora_alpha: int
    # Name and sha of the pre-merged model produced by merge_adapter.py on
    # the model-cache volume; vLLM serves these merged weights directly.
    merged_model_name: str
    expected_merged_sha256: str


@dataclass(frozen=True)
class HuggingFaceConfig:
    repo_id: str
    allow_overwrite: bool
    commit_message: str


@dataclass(frozen=True)
class ImageInputConfig:
    # Images accepted per decision; the routing backend attaches at most this
    # many, in placeholder order.
    max_images: int
    # Longest edge after downscaling. Bounds the vision tokens per image,
    # which sizes the engine's context window on top of maxPromptTokens.
    max_image_edge: int


@dataclass(frozen=True)
class ServiceConfig:
    served_model: str
    max_prompt_tokens: int
    max_actions: int
    max_thinking_tokens: int
    # Whether this adapter speaks the lease protocol ({"action","turns"}).
    # Advertised on /v1/models; the routing backend then offers its own
    # SELECTOR_LEASE_TURNS menu, so no lease lengths live in deploy config.
    lease_protocol: bool = False
    # Qwen chat-template reasoning effort. Evals serve with this set, so a
    # deploy without it renders a different prompt than the numbers were
    # measured under. None keeps the template's default effort.
    reasoning_strength: str | None = None
    # Present only for a multimodal merge (merge_adapter.py --multimodal):
    # the service then accepts image parts and advertises image_input on
    # /v1/models. None keeps the text-only contract.
    image_input: ImageInputConfig | None = None
    # Whether the adapter was trained on cache-grouped action labels ("A:high",
    # "A:low" for thinking levels sharing one prompt cache). Advertised on
    # /v1/models; the routing backend then sends those labels.
    cache_grouped_actions: bool = False
    # The lease lengths the adapter was trained to choose from, advertised on
    # /v1/models so the routing backend offers exactly these and states them
    # in the prompt. None keeps the backend's own menu.
    lease_turns: tuple[int, ...] | None = None


@dataclass(frozen=True)
class ModalConfig:
    app_name: str
    environment: str
    api_secret_name: str
    model_cache_volume: str
    model_cache_environment: str | None
    # Comma-separated fallback list, first entry preferred. A single pinned
    # type left prod unschedulable for 88 minutes during an A100 capacity
    # crunch (2026-08-03); every entry must fit the merged fp8 weights + KV.
    gpu: str
    gpu_min_containers: int
    gpu_max_containers: int
    gpu_scaledown_window_seconds: int
    gpu_startup_timeout_seconds: int
    gpu_timeout_seconds: int
    gpu_ephemeral_disk_mib: int
    gateway_min_containers: int
    gateway_max_containers: int
    gateway_scaledown_window_seconds: int
    gateway_timeout_seconds: int


@dataclass(frozen=True)
class RuntimeConfig:
    python: str
    cuda_image: str
    # Pinned on both the GPU and gateway images: they must tokenize
    # identically for the gateway's prompt validation to hold.
    transformers: str
    fastapi: str
    vllm: str


@dataclass(frozen=True)
class DeploymentConfig:
    schema_version: int
    artifact: ArtifactConfig
    hugging_face: HuggingFaceConfig
    service: ServiceConfig
    modal: ModalConfig
    runtime: RuntimeConfig

    def runtime_payload(self, adapter_dir: Path, hf_revision: str) -> dict[str, Any]:
        payload = asdict(self)
        payload["resolved"] = {
            "adapter_dir": str(adapter_dir.resolve()),
            "hf_revision": hf_revision,
        }
        return payload


@dataclass(frozen=True)
class ArtifactIdentity:
    adapter_sha256: str
    adapter_config_sha256: str
    adapter_size_bytes: int
    adapter_config_size_bytes: int
    target_modules: tuple[str, ...]


def load_deployment_config(path: Path) -> DeploymentConfig:
    raw = _read_json_object(path, "deployment config")
    _exact_keys(
        raw,
        {"schemaVersion", "artifact", "huggingFace", "service", "modal", "runtime"},
        "deployment config",
    )
    if raw["schemaVersion"] != 1:
        raise ValueError("deployment config schemaVersion must be 1")

    artifact = _object(raw["artifact"], "artifact")
    _exact_keys(
        artifact,
        {
            "expectedAdapterSha256",
            "baseModel",
            "baseRevision",
            "loraRank",
            "loraAlpha",
            "mergedModelName",
            "expectedMergedSha256",
        },
        "artifact",
    )
    expected_sha = _string(
        artifact["expectedAdapterSha256"], "artifact.expectedAdapterSha256"
    )
    if not _SHA256_PATTERN.fullmatch(expected_sha):
        raise ValueError("artifact.expectedAdapterSha256 must be a lowercase SHA-256")
    merged_sha = _string(
        artifact["expectedMergedSha256"], "artifact.expectedMergedSha256"
    )
    if not _SHA256_PATTERN.fullmatch(merged_sha):
        raise ValueError("artifact.expectedMergedSha256 must be a lowercase SHA-256")
    artifact_config = ArtifactConfig(
        expected_adapter_sha256=expected_sha,
        base_model=_string(artifact["baseModel"], "artifact.baseModel"),
        base_revision=_string(artifact["baseRevision"], "artifact.baseRevision"),
        lora_rank=_positive_integer(artifact["loraRank"], "artifact.loraRank"),
        lora_alpha=_positive_integer(artifact["loraAlpha"], "artifact.loraAlpha"),
        merged_model_name=_string(
            artifact["mergedModelName"], "artifact.mergedModelName"
        ),
        expected_merged_sha256=merged_sha,
    )

    hugging_face = _object(raw["huggingFace"], "huggingFace")
    _exact_keys(
        hugging_face,
        {"repoId", "allowOverwrite", "commitMessage"},
        "huggingFace",
    )
    repo_id = _string(hugging_face["repoId"], "huggingFace.repoId")
    if not _REPO_ID_PATTERN.fullmatch(repo_id):
        raise ValueError("huggingFace.repoId must be namespace/repository")
    if not isinstance(hugging_face["allowOverwrite"], bool):
        raise ValueError("huggingFace.allowOverwrite must be a boolean")
    hf_config = HuggingFaceConfig(
        repo_id=repo_id,
        allow_overwrite=hugging_face["allowOverwrite"],
        commit_message=_string(
            hugging_face["commitMessage"], "huggingFace.commitMessage"
        ),
    )

    service = _object(raw["service"], "service")
    _exact_keys(
        service,
        {
            "servedModel",
            "maxPromptTokens",
            "maxActions",
            "maxThinkingTokens",
            "leaseProtocol",
            "reasoningStrength",
            "imageInput",
            "cacheGroupedActions",
            "leaseTurns",
        },
        "service",
        optional={
            "leaseProtocol",
            "reasoningStrength",
            "imageInput",
            "cacheGroupedActions",
            "leaseTurns",
        },
    )
    max_thinking_tokens = service["maxThinkingTokens"]
    # 0 answers with the action directly.
    if (
        isinstance(max_thinking_tokens, bool)
        or not isinstance(max_thinking_tokens, int)
        or max_thinking_tokens < 0
    ):
        raise ValueError("service.maxThinkingTokens must be a non-negative integer")
    service_config = ServiceConfig(
        served_model=_string(service["servedModel"], "service.servedModel"),
        max_prompt_tokens=_positive_integer(
            service["maxPromptTokens"], "service.maxPromptTokens"
        ),
        max_actions=_bounded_integer(
            service["maxActions"], "service.maxActions", 2, MAX_ROUTER_ACTIONS
        ),
        max_thinking_tokens=max_thinking_tokens,
        lease_protocol=_lease_protocol(service.get("leaseProtocol")),
        reasoning_strength=_reasoning_strength(service.get("reasoningStrength")),
        image_input=_image_input(service.get("imageInput")),
        cache_grouped_actions=_optional_bool(
            service.get("cacheGroupedActions"), "service.cacheGroupedActions"
        ),
        lease_turns=_lease_turns(service.get("leaseTurns")),
    )
    if service_config.lease_turns is not None and not service_config.lease_protocol:
        raise ValueError("service.leaseTurns requires service.leaseProtocol")

    modal = _object(raw["modal"], "modal")
    modal_keys = {
        "appName",
        "environment",
        "apiSecretName",
        "modelCacheVolume",
        "modelCacheEnvironment",
        "gpu",
        "gpuMinContainers",
        "gpuMaxContainers",
        "gpuScaledownWindowSeconds",
        "gpuStartupTimeoutSeconds",
        "gpuTimeoutSeconds",
        "gpuEphemeralDiskMiB",
        "gatewayMinContainers",
        "gatewayMaxContainers",
        "gatewayScaledownWindowSeconds",
        "gatewayTimeoutSeconds",
    }
    _exact_keys(modal, modal_keys, "modal", optional={"modelCacheEnvironment"})
    app_name = _resource_name(modal["appName"], "modal.appName")
    api_secret_name = _resource_name(modal["apiSecretName"], "modal.apiSecretName")
    model_cache_volume = _resource_name(
        modal["modelCacheVolume"], "modal.modelCacheVolume"
    )
    gpu_min = _non_negative_integer(modal["gpuMinContainers"], "modal.gpuMinContainers")
    gpu_max = _positive_integer(modal["gpuMaxContainers"], "modal.gpuMaxContainers")
    gateway_min = _non_negative_integer(
        modal["gatewayMinContainers"], "modal.gatewayMinContainers"
    )
    gateway_max = _positive_integer(
        modal["gatewayMaxContainers"], "modal.gatewayMaxContainers"
    )
    if gpu_min > gpu_max:
        raise ValueError("modal.gpuMinContainers must not exceed gpuMaxContainers")
    if gateway_min > gateway_max:
        raise ValueError(
            "modal.gatewayMinContainers must not exceed gatewayMaxContainers"
        )
    ephemeral_disk = _positive_integer(
        modal["gpuEphemeralDiskMiB"], "modal.gpuEphemeralDiskMiB"
    )
    if ephemeral_disk < 512 * 1024:
        raise ValueError("modal.gpuEphemeralDiskMiB must be at least 524288")
    gpu_startup_timeout = _positive_integer(
        modal["gpuStartupTimeoutSeconds"],
        "modal.gpuStartupTimeoutSeconds",
    )
    gpu_timeout = _positive_integer(
        modal["gpuTimeoutSeconds"], "modal.gpuTimeoutSeconds"
    )
    gateway_timeout = _positive_integer(
        modal["gatewayTimeoutSeconds"], "modal.gatewayTimeoutSeconds"
    )
    minimum_gateway_timeout = gpu_startup_timeout + gateway_max * gpu_timeout
    if gateway_timeout < minimum_gateway_timeout:
        raise ValueError(
            "modal.gatewayTimeoutSeconds must cover gpuStartupTimeoutSeconds plus "
            "one gpuTimeoutSeconds window per gateway container"
        )
    modal_config = ModalConfig(
        app_name=app_name,
        environment=_string(modal["environment"], "modal.environment"),
        api_secret_name=api_secret_name,
        model_cache_volume=model_cache_volume,
        model_cache_environment=(
            _resource_name(modal["modelCacheEnvironment"], "modal.modelCacheEnvironment")
            if "modelCacheEnvironment" in modal
            else None
        ),
        gpu=_gpu_types(modal["gpu"], "modal.gpu"),
        gpu_min_containers=gpu_min,
        gpu_max_containers=gpu_max,
        gpu_scaledown_window_seconds=_positive_integer(
            modal["gpuScaledownWindowSeconds"],
            "modal.gpuScaledownWindowSeconds",
        ),
        gpu_startup_timeout_seconds=gpu_startup_timeout,
        gpu_timeout_seconds=gpu_timeout,
        gpu_ephemeral_disk_mib=ephemeral_disk,
        gateway_min_containers=gateway_min,
        gateway_max_containers=gateway_max,
        gateway_scaledown_window_seconds=_positive_integer(
            modal["gatewayScaledownWindowSeconds"],
            "modal.gatewayScaledownWindowSeconds",
        ),
        gateway_timeout_seconds=gateway_timeout,
    )

    runtime = _object(raw["runtime"], "runtime")
    runtime_keys = {
        "python",
        "cudaImage",
        "transformers",
        "fastapi",
        "vllm",
    }
    _exact_keys(runtime, runtime_keys, "runtime")
    runtime_config = RuntimeConfig(
        python=_string(runtime["python"], "runtime.python"),
        cuda_image=_string(runtime["cudaImage"], "runtime.cudaImage"),
        transformers=_string(runtime["transformers"], "runtime.transformers"),
        fastapi=_string(runtime["fastapi"], "runtime.fastapi"),
        vllm=_string(runtime["vllm"], "runtime.vllm"),
    )
    return DeploymentConfig(
        schema_version=1,
        artifact=artifact_config,
        hugging_face=hf_config,
        service=service_config,
        modal=modal_config,
        runtime=runtime_config,
    )


def validate_checkpoint(checkpoint: Path, config: DeploymentConfig) -> ArtifactIdentity:
    checkpoint = checkpoint.resolve()
    if not checkpoint.is_dir():
        raise ValueError(f"checkpoint is not a directory: {checkpoint}")
    adapter_path = checkpoint / "adapter_model.safetensors"
    adapter_config_path = checkpoint / "adapter_config.json"
    for path in (adapter_path, adapter_config_path):
        if not path.is_file():
            raise ValueError(f"checkpoint is missing required file: {path.name}")
        if path.is_symlink():
            raise ValueError(f"checkpoint artifact must not be a symlink: {path.name}")

    adapter_sha = sha256_file(adapter_path)
    if adapter_sha != config.artifact.expected_adapter_sha256:
        raise ValueError(
            "adapter SHA-256 mismatch: "
            f"expected {config.artifact.expected_adapter_sha256}, got {adapter_sha}"
        )
    adapter_config = _read_json_object(adapter_config_path, "adapter config")
    expected_values = {
        "base_model_name_or_path": config.artifact.base_model,
        "r": config.artifact.lora_rank,
        "lora_alpha": config.artifact.lora_alpha,
    }
    for key, expected in expected_values.items():
        if adapter_config.get(key) != expected:
            raise ValueError(
                f"adapter config {key} mismatch: expected {expected!r}, "
                f"got {adapter_config.get(key)!r}"
            )
    if adapter_config.get("inference_mode") is not True:
        raise ValueError("adapter config inference_mode must be true")
    target_modules = adapter_config.get("target_modules")
    if (
        not isinstance(target_modules, list)
        or not target_modules
        or any(not isinstance(module, str) or not module for module in target_modules)
    ):
        raise ValueError(
            "adapter config target_modules must be a non-empty string list"
        )
    return ArtifactIdentity(
        adapter_sha256=adapter_sha,
        adapter_config_sha256=sha256_file(adapter_config_path),
        adapter_size_bytes=adapter_path.stat().st_size,
        adapter_config_size_bytes=adapter_config_path.stat().st_size,
        target_modules=tuple(target_modules),
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read {label} {path}: {error}") from error
    return _object(value, label)


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _exact_keys(
    value: dict[str, Any],
    expected: set[str],
    label: str,
    optional: set[str] | None = None,
) -> None:
    actual = set(value)
    required = expected - (optional or set())
    if not required <= actual or not actual <= expected:
        missing = sorted(required - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"{label} keys mismatch; missing={missing}, unknown={unknown}")


def _lease_protocol(value: Any) -> bool:
    return _optional_bool(value, "service.leaseProtocol")


def _lease_turns(value: Any) -> tuple[int, ...] | None:
    if value is None:
        return None
    lease_turns = _object(value, "service.leaseTurns")
    _exact_keys(lease_turns, {"min", "max"}, "service.leaseTurns")
    minimum = _bounded_integer(lease_turns["min"], "service.leaseTurns.min", 1, 1000)
    maximum = _bounded_integer(lease_turns["max"], "service.leaseTurns.max", minimum, 1000)
    return tuple(range(minimum, maximum + 1))


def _optional_bool(value: Any, label: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


def _image_input(value: Any) -> ImageInputConfig | None:
    if value is None:
        return None
    image_input = _object(value, "service.imageInput")
    _exact_keys(image_input, {"maxImages", "maxImageEdge"}, "service.imageInput")
    return ImageInputConfig(
        max_images=_bounded_integer(
            image_input["maxImages"], "service.imageInput.maxImages", 1, 64
        ),
        max_image_edge=_bounded_integer(
            image_input["maxImageEdge"], "service.imageInput.maxImageEdge", 64, 4096
        ),
    )


def _reasoning_strength(value: Any) -> str | None:
    if value is None:
        return None
    # Qwen3.8+ template efforts; there is no "high" (see model_family.py).
    if value not in ("low", "medium", "xhigh"):
        raise ValueError("service.reasoningStrength must be low, medium, or xhigh")
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")
    return value


def _gpu_types(value: Any, label: str) -> str:
    result = _string(value, label)
    types = [token.strip() for token in result.split(",")]
    if any(not token for token in types):
        raise ValueError(f"{label} must be comma-separated GPU types")
    return ",".join(types)


def _resource_name(value: Any, label: str) -> str:
    result = _string(value, label)
    if not _RESOURCE_NAME_PATTERN.fullmatch(result):
        raise ValueError(f"{label} must be a lowercase Modal resource name")
    return result


def _positive_integer(value: Any, label: str) -> int:
    return _bounded_integer(value, label, 1, 2**31 - 1)


def _non_negative_integer(value: Any, label: str) -> int:
    return _bounded_integer(value, label, 0, 2**31 - 1)


def _bounded_integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ValueError(f"{label} must be an integer from {minimum} to {maximum}")
    return value
