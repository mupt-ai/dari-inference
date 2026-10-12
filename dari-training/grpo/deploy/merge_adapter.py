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

Usage (run in the Modal environment that owns the model cache):
  uv run --with modal==1.5.2 modal run -e dari-prod merge_adapter.py \
      --adapter-repo dari-ai/router-slm-v3 --adapter-revision v40 \
      --base Qwen/Qwen3.6-35B-A3B --base-revision <sha> --out router-slm-v3-v40-merged

Add ``--multimodal`` to keep the base's vision tower so the served policy can
take request images (service.imageInput in the deploy config). The adapter was
trained on the causal-LM view of the text tower, so its tensors are remapped
onto the composite module names and every tensor must land exactly once.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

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
        "safetensors",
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
    multimodal: bool = False,
) -> dict[str, str]:
    import hashlib
    import json
    import shutil
    from pathlib import Path

    import torch
    from huggingface_hub import hf_hub_download, snapshot_download
    from huggingface_hub.errors import EntryNotFoundError
    from transformers import AutoModelForCausalLM, AutoTokenizer

    out_dir = Path("/model-cache/merged") / out_name
    manifest_path = out_dir / "merge-manifest.json"
    requested = {
        "adapter_repo": adapter_repo,
        "adapter_revision": adapter_revision,
        "base": base,
        "base_revision": base_revision,
        "multimodal": multimodal,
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

    adapter_dir = Path(snapshot_download(adapter_repo, revision=adapter_revision))
    tokenizer = AutoTokenizer.from_pretrained(base, revision=base_revision)
    if multimodal:
        from transformers import AutoModelForImageTextToText

        model = AutoModelForImageTextToText.from_pretrained(
            base,
            revision=base_revision,
            dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        )
    else:
        model = AutoModelForCausalLM.from_pretrained(
            base,
            revision=base_revision,
            dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        )
    model = apply_adapter(model, adapter_dir)

    out_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out_dir, safe_serialization=True)
    tokenizer.save_pretrained(out_dir)

    # When the base repo wraps the text model in a composite (omni/VL) config,
    # the causal-LM extraction saves a text-only config that vLLM's
    # ForCausalLM implementation refuses to parse. Keep the composite config,
    # pointed at the text-only architecture. A multimodal merge keeps the
    # composite model itself, so its saved config is already right. Either
    # way, carry the processor files the multimodal renderer resolves at
    # engine start; they are copied rather than loaded because instantiating
    # the processor here would pull in torchvision for its video branch.
    from transformers import AutoConfig

    repo_config = AutoConfig.from_pretrained(base, revision=base_revision)
    if repo_config.__class__ is not model.config.__class__:
        if multimodal:
            raise RuntimeError("multimodal merge did not load the composite model")
        repo_config.architectures = [type(model).__name__]
        repo_config.save_pretrained(out_dir)
    if repo_config.__class__ is not model.config.__class__ or multimodal:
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
        "multimodal": multimodal,
        "shards": str(len(shards)),
    }
    manifest_path.write_text(json.dumps(manifest, indent=1))
    cache.commit()
    return manifest


# The text tower's modules are `model.layers.*` in the causal-LM view the
# adapter was trained on and `model.language_model.layers.*` inside the
# composite model. PEFT injects LoRA by module-name suffix, so the layers land
# in the right place either way, but its weight loading matches full names and
# would silently leave every LoRA tensor at zero. Load the tensors by hand and
# insist on an exact one-to-one match so a no-op merge cannot ship.
def apply_adapter(model: Any, adapter_dir: Path) -> Any:
    from peft import LoraConfig, get_peft_model, get_peft_model_state_dict, set_peft_model_state_dict
    from safetensors.torch import load_file

    peft_model = get_peft_model(model, LoraConfig.from_pretrained(str(adapter_dir)))
    # An adapter on lm_head would otherwise expect the base lm_head weight
    # among its tensors; only the LoRA factors belong to the adapter.
    expected = set(get_peft_model_state_dict(peft_model, save_embedding_layers=False).keys())
    adapter_weights = load_file(str(adapter_dir / "adapter_model.safetensors"))
    remapped = {remap_adapter_key(key, expected): value for key, value in adapter_weights.items()}
    missing = expected - set(remapped)
    unexpected = set(remapped) - expected
    if missing or unexpected or len(remapped) != len(adapter_weights):
        raise RuntimeError(
            "adapter tensors do not match the model's LoRA modules: "
            f"{len(missing)} missing, {len(unexpected)} unexpected, "
            f"{len(adapter_weights) - len(remapped)} collided"
        )
    set_peft_model_state_dict(peft_model, remapped)
    return peft_model.merge_and_unload()


TEXT_TOWER_PREFIX = "base_model.model.model.layers."
COMPOSITE_TEXT_TOWER_PREFIX = "base_model.model.model.language_model.layers."


def remap_adapter_key(key: str, expected: set[str]) -> str:
    if key in expected:
        return key
    if key.startswith(TEXT_TOWER_PREFIX):
        composite = COMPOSITE_TEXT_TOWER_PREFIX + key[len(TEXT_TOWER_PREFIX):]
        if composite in expected:
            return composite
    return key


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
