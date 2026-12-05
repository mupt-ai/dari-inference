# /// script
# requires-python = ">=3.10"
# dependencies = ["modal==1.5.2"]
# ///
"""Merge a frozen LoRA adapter into its base model on Modal.

The merge itself is dari/policy-server/merge_weights.py. Here it runs once on a CPU-only
container (no GPU billing), writes the merged model to the shared model cache
volume, and prints the artifact path plus a sha256 manifest for the
deployment config to pin.

Usage (run in the Modal environment that owns the model cache):
  uv run --with modal==1.5.2 modal run -e dari-prod merge_adapter.py \
      --adapter-repo dari-ai/dari-router-1.1 --adapter-revision <sha> \
      --base Qwen/Qwen3.8-27B --base-revision <sha> --out dari-router-1-1-merged

Add ``--multimodal`` to keep the base's vision tower so the served policy can
take request images (service.imageInput in the deploy config). The adapter was
trained on the causal-LM view of the text tower, so its tensors are remapped
onto the composite module names and every tensor must land exactly once.
"""

from __future__ import annotations

import os
from pathlib import Path

import modal

APP_NAME = "router-adapter-merge"
# Must name the same volume as the deploy config's modal.modelCacheVolume, or
# the server will look for the merged weights on a volume this job never
# wrote to. Override for non-default deploys.
CACHE_VOLUME = os.environ.get(
    "MERGE_CACHE_VOLUME", "router-grpo-huggingface-cache"
)
HF_SECRET = os.environ.get("MERGE_HF_SECRET", "huggingface")


def merge_hf_secret() -> modal.Secret:
    token = os.environ.get("MERGE_HF_TOKEN")
    if token:
        return modal.Secret.from_dict({"HF_TOKEN": token})
    return modal.Secret.from_name(HF_SECRET)


# Inside the container there is no checkout; the image holds merge_weights.py
# next to this file.
HERE = Path(__file__).resolve().parent
POLICY_SERVER = next(
    (
        parent / "dari" / "policy-server"
        for parent in HERE.parents
        if (parent / "dari" / "policy-server").is_dir()
    ),
    HERE,
)

app = modal.App(APP_NAME)
cache = modal.Volume.from_name(CACHE_VOLUME, create_if_missing=False)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "accelerate>=1.10,<2",
        "peft==0.18.1",
        "torch==2.12.1",
        "transformers==5.13.0",
        "huggingface_hub",
        "safetensors",
    )
    .env({"HF_HOME": "/model-cache/huggingface", "PYTHONPATH": "/root"})
    .add_local_file(
        str(POLICY_SERVER / "merge_weights.py"),
        "/root/merge_weights.py",
        copy=True,
    )
)


@app.function(
    image=image,
    volumes={"/model-cache": cache},
    memory=196_608,
    cpu=16,
    timeout=4 * 60 * 60,
    secrets=[merge_hf_secret()],
)
def merge(
    adapter_repo: str,
    adapter_revision: str,
    base: str,
    base_revision: str,
    out_name: str,
    multimodal: bool = False,
) -> dict[str, str]:
    from merge_weights import merge as merge_weights

    manifest = merge_weights(
        adapter_repo,
        adapter_revision,
        base,
        base_revision,
        Path("/model-cache/merged") / out_name,
        multimodal,
    )
    cache.commit()
    return manifest


@app.local_entrypoint()
def main(
    adapter_repo: str,
    adapter_revision: str,
    base: str,
    base_revision: str,
    out: str,
    multimodal: bool = False,
) -> None:
    result = merge.remote(
        adapter_repo, adapter_revision, base, base_revision, out, multimodal
    )
    for key, value in result.items():
        print(f"{key}: {value}")
