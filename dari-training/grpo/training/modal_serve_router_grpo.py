"""Deploy the clean-base GRPO policy server on two Modal H100s."""

import os
from pathlib import Path
import secrets
from typing import Any

import modal


DEFAULT_APP_NAME = "router-grpo-prod-hard10-base-200-20260714"
APP_NAME = os.environ.get("GRPO_MODAL_APP_NAME", DEFAULT_APP_NAME)
MODEL_ID = "Qwen/Qwen3.6-35B-A3B"
# Thinking tokens per routing decision, closer included; 0 samples the action
# directly. Every token here lands on router latency at serving time, so raise
# it deliberately and keep the deployed serving budget in step with it.
MAX_THINKING_TOKENS = int(os.environ.get("GRPO_MAX_THINKING_TOKENS", "256"))
QUANT = os.environ.get("GRPO_QUANT", "bf16")
CHECKPOINT_ROOT = Path("/checkpoints/run")
TRAINING_DIR = Path(__file__).parent

checkpoint_volume = modal.Volume.from_name(
    os.environ.get("GRPO_MODAL_CHECKPOINT_VOLUME", APP_NAME),
    create_if_missing=True,
)
model_cache_volume = modal.Volume.from_name(
    "router-grpo-huggingface-cache",
    create_if_missing=True,
)
policy_secret = modal.Secret.from_name(os.environ.get("GRPO_MODAL_POLICY_SECRET", APP_NAME))

image = (
    modal.Image.from_registry(
        "nvidia/cuda:13.0.2-cudnn-devel-ubuntu22.04",
        add_python="3.10",
    )
    .pip_install(
        "accelerate>=1.10,<2",
        "bitsandbytes==0.49.2",
        "fastapi[standard]>=0.116,<1",
        "peft==0.18.1",
        "torch==2.12.1",
        "transformers==5.13.0",
    )
    .env(
        {
            "HF_HOME": "/model-cache/huggingface",
            "HF_XET_HIGH_PERFORMANCE": "1",
            "PYTHONPATH": "/root",
            # Module constants are read inside the container, where deploy-time
            # shell exports do not exist; bake the budget into the image env so
            # the deployed value is the one the deployer chose.
            "GRPO_MAX_THINKING_TOKENS": str(MAX_THINKING_TOKENS),
            "GRPO_QUANT": QUANT,
            # Hours of long-prompt batches fragment the caching allocator into
            # an OOM that wedges cuDNN; expandable segments let freed blocks be
            # reshaped instead of stranded.
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
        }
    )
    .add_local_file(str(TRAINING_DIR / "router_grpo.py"), "/root/router_grpo.py")
    .add_local_file(str(TRAINING_DIR / "model_family.py"), "/root/model_family.py")
    .add_local_file(str(TRAINING_DIR / "qwen.py"), "/root/qwen.py")
    .add_local_file(str(TRAINING_DIR / "meta.py"), "/root/meta.py")
    .add_local_file(str(TRAINING_DIR / "policy_requests.py"), "/root/policy_requests.py")
    .add_local_file(str(TRAINING_DIR / "training_loop.py"), "/root/training_loop.py")
    .add_local_file(str(TRAINING_DIR / "policy_runtime.py"), "/root/policy_runtime.py")
)

app = modal.App(APP_NAME)


@app.cls(
    image=image,
    # bf16 needs two H100s (67 GiB of weights plus update activations); NF4
    # inference-only deployments fit one.
    gpu=os.environ.get("GRPO_MODAL_GPU", "H100:2"),
    min_containers=1,
    max_containers=1,
    startup_timeout=60 * 60,
    timeout=24 * 60 * 60,
    ephemeral_disk=512 * 1024,
    secrets=[policy_secret],
    volumes={
        "/checkpoints": checkpoint_volume,
        "/model-cache": model_cache_volume,
    },
)
# Concurrent requests must reach the runtime together or its sample-batching
# worker only ever sees batches of one and every decision pays a full solo
# decode. The runtime serializes GPU work internally under its own lock.
@modal.concurrent(max_inputs=16)
class RouterGrpoPolicy:
    @modal.enter()
    def load(self) -> None:
        from policy_runtime import GrpoPolicyConfig, GrpoPolicyRuntime

        CHECKPOINT_ROOT.mkdir(parents=True, exist_ok=True)
        self.runtime = GrpoPolicyRuntime(
            GrpoPolicyConfig(
                output_dir=CHECKPOINT_ROOT,
                model_name=MODEL_ID,
                resume_checkpoint=latest_durable_checkpoint(CHECKPOINT_ROOT),
                learning_rate=1e-5,
                lora_r=32,
                lora_alpha=64,
                clip_epsilon=0.2,
                temperature=1.0,
                max_prompt_tokens=131_072,
                # Router prompts grow with conversation history and cross
                # 8k tokens around turn 14; a lower cap silently drops those
                # decisions from every update.
                max_update_prompt_tokens=16_384,
                max_thinking_tokens=MAX_THINKING_TOKENS,
                # A decode at the full thinking budget runs minutes, so waiting
                # tens of seconds to coalesce the concurrent trajectories into
                # one batch is trivially worth it.
                max_sample_batch_size=8,
                sample_batch_wait_seconds=20.0,
                max_grad_norm=1.0,
                seed=7,
            )
        )
        try:
            model_cache_volume.commit()
        except Exception as error:
            print(f"model cache commit failed: {type(error).__name__}: {error}", flush=True)

    @modal.exit()
    def persist_before_exit(self) -> None:
        checkpoint_volume.commit()

    @modal.asgi_app()
    def web(self):
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.concurrency import run_in_threadpool
        from policy_requests import parse_sample_request, parse_update_request

        web_app = FastAPI()

        async def request_body(request: Request) -> dict[str, Any]:
            expected = os.environ["GRPO_POLICY_TOKEN"]
            authorization = request.headers.get("authorization", "")
            if not secrets.compare_digest(authorization, f"Bearer {expected}"):
                raise HTTPException(status_code=401, detail="Unauthorized")
            parsed = await request.json()
            if not isinstance(parsed, dict):
                raise HTTPException(status_code=400, detail="Request body must be an object")
            return parsed

        # Runtime calls block for minutes; run them in the threadpool so the
        # event loop keeps accepting the other trajectories' requests. Blocking
        # the loop would serialize requests before the sample-batching worker
        # ever saw them.
        async def invoke(operation):
            try:
                return await run_in_threadpool(operation)
            except (ValueError, KeyError, TypeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            except Exception as error:
                raise HTTPException(
                    status_code=500,
                    detail=f"{type(error).__name__}: {error}",
                ) from error

        @web_app.post("/health")
        async def health(request: Request):
            await request_body(request)
            return self.runtime.health()

        @web_app.post("/sample")
        async def sample(request: Request):
            body = await request_body(request)
            return await invoke(lambda: self.runtime.sample(parse_sample_request(body)))

        @web_app.post("/update")
        async def update(request: Request):
            body = await request_body(request)

            def apply_and_commit():
                result = self.runtime.update(parse_update_request(body))
                try:
                    checkpoint_volume.commit()
                except Exception as error:
                    message = (
                        "checkpoint volume commit failed after optimizer update; "
                        "restart from the last durable checkpoint before retrying"
                    )
                    self.runtime.mark_fatal(message)
                    raise RuntimeError(message) from error
                return result

            return await invoke(apply_and_commit)

        return web_app


def latest_durable_checkpoint(root: Path) -> Path | None:
    checkpoints = [
        path
        for path in root.glob("checkpoint-*")
        if path.is_dir() and (path / "training_state.pt").is_file()
    ]
    return max(checkpoints, key=lambda path: path.name, default=None)
