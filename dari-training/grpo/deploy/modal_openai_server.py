"""Modal hosting for the routing policy service, deployed by deploy_openai.py.

The service itself lives in dari/policy-server (the public repo); this file
only adds Modal's images, volume, secret, autoscaling, and the CPU gateway that authenticates
and validates requests so an unauthorized or malformed request never starts
a GPU.
"""

import json
import os
import sys
from pathlib import Path

import modal

# The service code is the public one in dari/policy-server. Inside the Modal
# containers there is no checkout; with_sources puts those files next to this one.
HERE = Path(__file__).resolve().parent
POLICY_SERVER = next(
    (
        parent / "dari" / "policy-server"
        for parent in HERE.parents
        if (parent / "dari" / "policy-server").is_dir()
    ),
    HERE,
)
sys.path.insert(0, str(POLICY_SERVER))

from policy_service import PolicyEngine, create_app, validate_prompt


def requirement(package: str, version: str) -> str:
    return (
        f"{package}{version}"
        if version.startswith(("<", ">", "=", "!", "~"))
        else f"{package}=={version}"
    )


try:
    DEPLOY_CONFIG_JSON = os.environ["GRPO_MODAL_DEPLOY_CONFIG_JSON"]
    CONFIG = json.loads(DEPLOY_CONFIG_JSON)
except (KeyError, json.JSONDecodeError) as error:
    raise RuntimeError(
        "GRPO_MODAL_DEPLOY_CONFIG_JSON must contain the resolved deployment config"
    ) from error

ARTIFACT = CONFIG["artifact"]
MODAL = CONFIG["modal"]
RUNTIME = CONFIG["runtime"]
SOURCE_FILES = ("policy_service.py", "openai_contract.py", "image_input.py")

model_cache_volume = modal.Volume.from_name(
    MODAL["model_cache_volume"],
    environment_name=MODAL["model_cache_environment"],
    create_if_missing=False,
)
api_secret = modal.Secret.from_name(
    MODAL["api_secret_name"],
    required_keys=["MODAL_OPENAI_API_KEY"],
)


def with_sources(image: modal.Image) -> modal.Image:
    for name in SOURCE_FILES:
        image = image.add_local_file(
            str(POLICY_SERVER / name), f"/root/{name}", copy=True
        )
    return image


gateway_image = with_sources(
    modal.Image.debian_slim(python_version=RUNTIME["python"])
    .pip_install(
        requirement("fastapi[standard]", RUNTIME["fastapi"]),
        requirement("transformers", RUNTIME["transformers"]),
    )
    .env(
        {
            "GRPO_MODAL_DEPLOY_CONFIG_JSON": DEPLOY_CONFIG_JSON,
            "HF_HOME": "/model-cache/huggingface",
            "HF_HUB_OFFLINE": "1",
            "PYTHONPATH": "/root",
            "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
        }
    )
)

vllm_image = with_sources(
    modal.Image.from_registry(
        RUNTIME["cuda_image"],
        add_python=RUNTIME["python"],
    )
    .pip_install(
        requirement("vllm", RUNTIME["vllm"]),
        # Pinned to match the gateway image: both sides tokenize with
        # apply_chat_template, and a version skew can disagree on tokens.
        requirement("transformers", RUNTIME["transformers"]),
        requirement("fastapi[standard]", RUNTIME["fastapi"]),
    )
    .env(
        {
            "HF_HOME": "/model-cache/huggingface",
            "HF_HUB_OFFLINE": "1",
            "PYTHONPATH": "/root",
            "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "VLLM_DISABLE_COMPILE_CACHE": "0",
            "GRPO_MODAL_DEPLOY_CONFIG_JSON": DEPLOY_CONFIG_JSON,
        }
    )
)

app = modal.App(MODAL["app_name"])


class VllmModel:
    @modal.enter()
    def load(self) -> None:
        self.policy = PolicyEngine(CONFIG, Path("/model-cache"))

    @modal.exit()
    def stop_engine(self) -> None:
        # Without this, SIGINT drains wedge on vLLM's multiprocessing atexit
        # join and Modal escalates to grace-period or heartbeat-timeout kills
        # (900s on 2026-08-03), stalling replacement.
        policy = getattr(self, "policy", None)
        if policy is not None:
            policy.shutdown()

    @modal.method()
    async def complete(self, body: dict) -> dict:
        return await self.policy.complete(body)


# The vLLM engine batches concurrent requests continuously, so the GPU
# class takes many inputs per container.
Model = app.cls(
    image=vllm_image,
    # Fallback list: the scheduler takes the first type with capacity.
    gpu=MODAL["gpu"].split(","),
    min_containers=MODAL["gpu_min_containers"],
    max_containers=MODAL["gpu_max_containers"],
    scaledown_window=MODAL["gpu_scaledown_window_seconds"],
    startup_timeout=MODAL["gpu_startup_timeout_seconds"],
    timeout=MODAL["gpu_timeout_seconds"],
    ephemeral_disk=MODAL["gpu_ephemeral_disk_mib"],
    volumes={"/model-cache": model_cache_volume},
)(modal.concurrent(max_inputs=32)(VllmModel))


@app.function(
    image=gateway_image,
    secrets=[api_secret],
    min_containers=MODAL["gateway_min_containers"],
    max_containers=MODAL["gateway_max_containers"],
    scaledown_window=MODAL["gateway_scaledown_window_seconds"],
    timeout=MODAL["gateway_timeout_seconds"],
    volumes={"/model-cache": model_cache_volume},
)
# The gateway only validates and proxies awaits to the GPU class, so it is
# IO-bound; serializing it would cap the whole app at gateway_max_containers
# concurrent requests no matter how many GPU containers are up.
@modal.concurrent(max_inputs=64)
@modal.asgi_app()
def web():
    from transformers import AutoTokenizer

    gateway_tokenizer = AutoTokenizer.from_pretrained(
        ARTIFACT["base_model"],
        revision=ARTIFACT["base_revision"],
        local_files_only=True,
    )

    def validate(body: dict) -> None:
        validate_prompt(CONFIG["service"], gateway_tokenizer, body)

    async def complete(body: dict) -> dict:
        # create_app abandons this wait after POLICY_WAIT_SECONDS, and Modal
        # then cancels the queued GPU input.
        return await Model().complete.remote.aio(body)

    return create_app(CONFIG, os.environ["MODAL_OPENAI_API_KEY"], complete, validate)
