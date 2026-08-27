# /// script
# requires-python = ">=3.10"
# dependencies = ["modal==1.5.2"]
# ///
"""Merge a frozen LoRA adapter into its base model on Modal.

vLLM serving wants plain merged weights: the adapter targets hybrid-attention
and MoE modules that LoRA runtimes do not cover. The merge runs once on a
CPU-only container (no GPU billing), writes the merged model to the shared
model cache volume, and prints the artifact path plus a sha256 manifest for
the deployment config to pin.

Usage:
  uv run merge_adapter.py --adapter-repo dari-ai/router-slm-v2 --adapter-revision v40 \
      --base Qwen/Qwen3.6-35B-A3B --base-revision <sha> --out router-slm-v2-v40-merged
"""

from __future__ import annotations

import os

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
    )
    .env({"HF_HOME": "/model-cache/huggingface"})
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
) -> dict[str, str]:
    import hashlib
    import json
    import shutil
    from pathlib import Path

    import torch
    from huggingface_hub import hf_hub_download, snapshot_download
    from huggingface_hub.errors import EntryNotFoundError
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    out_dir = Path("/model-cache/merged") / out_name
    manifest_path = out_dir / "merge-manifest.json"
    requested = {
        "adapter_repo": adapter_repo,
        "adapter_revision": adapter_revision,
        "base": base,
        "base_revision": base_revision,
    }
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        recorded = {key: manifest.get(key) for key in requested}
        if recorded != requested:
            raise RuntimeError(
                f"merged artifact {out_name} was built from {recorded}, "
                f"not the requested {requested}; pick a new --out name"
            )
        return manifest
    # A directory without a manifest is a crashed earlier attempt; stale
    # shards would contaminate the digest of the fresh merge.
    if out_dir.exists():
        shutil.rmtree(out_dir)

    adapter_dir = snapshot_download(adapter_repo, revision=adapter_revision)
    tokenizer = AutoTokenizer.from_pretrained(base, revision=base_revision)
    model = AutoModelForCausalLM.from_pretrained(
        base,
        revision=base_revision,
        dtype=torch.bfloat16,
        low_cpu_mem_usage=True,
    )
    model = PeftModel.from_pretrained(model, adapter_dir)
    model = model.merge_and_unload()

    out_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out_dir, safe_serialization=True)
    tokenizer.save_pretrained(out_dir)

    # When the base repo wraps the text model in a composite (omni/VL) config,
    # the causal-LM extraction saves a text-only config that vLLM's
    # ForCausalLM implementation refuses to parse. Keep the composite config,
    # pointed at the text-only architecture, and carry the processor files the
    # multimodal renderer resolves at engine start.
    from transformers import AutoConfig

    repo_config = AutoConfig.from_pretrained(base, revision=base_revision)
    if repo_config.__class__ is not model.config.__class__:
        repo_config.architectures = [type(model).__name__]
        repo_config.save_pretrained(out_dir)
        for name in (
            "preprocessor_config.json",
            "processor_config.json",
            "video_preprocessor_config.json",
        ):
            try:
                cached = hf_hub_download(base, name, revision=base_revision)
            except EntryNotFoundError:
                continue
            shutil.copy(cached, out_dir / name)

    shards = sorted(out_dir.glob("*.safetensors"))
    digest = hashlib.sha256()
    for shard in shards:
        digest.update(shard.read_bytes())
    manifest = {
        "merged_dir": str(out_dir),
        "merged_sha256": digest.hexdigest(),
        "adapter_repo": adapter_repo,
        "adapter_revision": adapter_revision,
        "base": base,
        "base_revision": base_revision,
        "shards": str(len(shards)),
    }
    manifest_path.write_text(json.dumps(manifest, indent=1))
    cache.commit()
    return manifest


@app.local_entrypoint()
def main(
    adapter_repo: str,
    adapter_revision: str,
    base: str,
    base_revision: str,
    out: str,
) -> None:
    result = merge.remote(adapter_repo, adapter_revision, base, base_revision, out)
    for key, value in result.items():
        print(f"{key}: {value}")
