"""Deploy the clean-base GRPO policy server on one Modal H100."""

import os
from pathlib import Path
import secrets
from types import SimpleNamespace
from typing import Any

import modal


APP_NAME = "router-grpo-prod-hard10-base-200-20260714"
MODEL_ID = "Qwen/Qwen3.6-35B-A3B"
CHECKPOINT_ROOT = Path("/checkpoints/run")
TRAINING_DIR = Path(__file__).parent

checkpoint_volume = modal.Volume.from_name(
    "router-grpo-prod-hard10-base-200-20260714",
    create_if_missing=True,
)
model_cache_volume = modal.Volume.from_name(
    "router-grpo-huggingface-cache",
    create_if_missing=True,
)
policy_secret = modal.Secret.from_name("router-grpo-prod-hard10-base-200-20260714")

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
        }
    )
    .add_local_file(str(TRAINING_DIR / "router_grpo.py"), "/root/router_grpo.py")
    .add_local_file(str(TRAINING_DIR / "router_policy.py"), "/root/router_policy.py")
    .add_local_file(
        str(TRAINING_DIR / "serve_router_grpo.py"),
        "/root/serve_router_grpo.py",
    )
)

app = modal.App(APP_NAME)


@app.cls(
    image=image,
    gpu="H100",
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
@modal.concurrent(max_inputs=1)
class RouterGrpoPolicy:
    @modal.enter()
    def load(self) -> None:
        from serve_router_grpo import GrpoPolicyRuntime

        CHECKPOINT_ROOT.mkdir(parents=True, exist_ok=True)
        resume_from = latest_durable_checkpoint(CHECKPOINT_ROOT)
        args = SimpleNamespace(
            out=str(CHECKPOINT_ROOT),
            model=MODEL_ID,
            resume_from_checkpoint=(str(resume_from) if resume_from is not None else None),
            host="0.0.0.0",
            port=8765,
            lr=1e-5,
            lora_r=32,
            lora_alpha=64,
            clip_epsilon=0.2,
            temperature=1.0,
            max_prompt_tokens=65536,
            max_update_prompt_tokens=8192,
            max_grad_norm=1.0,
            seed=7,
        )
        self.runtime = GrpoPolicyRuntime(args)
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

        def invoke(operation):
            try:
                return operation()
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
            return invoke(lambda: self.runtime.sample(body))

        @web_app.post("/update")
        async def update(request: Request):
            body = await request_body(request)

            def apply_and_commit():
                result = self.runtime.update(body)
                try:
                    checkpoint_volume.commit()
                except Exception as error:
                    self.runtime.fatal_error = (
                        "checkpoint volume commit failed after optimizer update; "
                        "restart from the last durable checkpoint before retrying"
                    )
                    raise RuntimeError(self.runtime.fatal_error) from error
                return result

            return invoke(apply_and_commit)

        return web_app


def latest_durable_checkpoint(root: Path) -> Path | None:
    checkpoints = [
        path
        for path in root.glob("checkpoint-*")
        if path.is_dir() and (path / "training_state.pt").is_file()
    ]
    return max(checkpoints, key=lambda path: path.name, default=None)
