"""Export a Tinker LoRA checkpoint as a PEFT adapter grpo/deploy can merge.

Loads the saved weights into a fresh LoRA training client, asks Tinker to write
them in external format, downloads them into --out/tinker, and converts them
into --out/adapter_config.json + adapter_model.safetensors.

Tinker's Qwen3.5-family LoRA differs from the Hugging Face model in two places:
- linear attention trains separate in_proj_q/in_proj_k/in_proj_v adapters where
  HF has one fused in_proj_qkv (split q, k, v in that order). The three become
  one rank-3r adapter: A stacked, B block-diagonal, so B @ A is exactly the
  three deltas side by side.
- the unembedding is `model.unembed_tokens` where HF has `lm_head`.

  uv run --with 'tinker>=0.30.4' --with numpy --with safetensors \\
    python export_tinker_adapter.py \\
    --checkpoint tinker://<run>/weights/checkpoint-0085 \\
    --name dari-router-1-1-v85 --base Qwen/Qwen3.8-27B --out /path/to/adapter
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.request
from pathlib import Path

import numpy as np
from safetensors.numpy import load_file, save_file

LINEAR_QKV = re.compile(r"^(?P<prefix>.*\.linear_attn)\.in_proj_(?P<part>[qkv])\.lora_(?P<ab>[AB])\.weight$")
TINKER_UNEMBED = "base_model.model.model.unembed_tokens."
HF_UNEMBED = "base_model.model.lm_head."


def to_peft_adapter(raw_dir: Path, out_dir: Path, base_model: str) -> None:
    config = json.loads((raw_dir / "adapter_config.json").read_text())
    rank = config["r"]
    tensors = load_file(str(raw_dir / "adapter_model.safetensors"))

    converted: dict[str, np.ndarray] = {}
    fused: dict[str, dict[str, dict[str, np.ndarray]]] = {}
    for key, value in tensors.items():
        match = LINEAR_QKV.match(key)
        if match:
            fused.setdefault(match["prefix"], {}).setdefault(match["part"], {})[match["ab"]] = value
        elif key.startswith(TINKER_UNEMBED):
            converted[HF_UNEMBED + key[len(TINKER_UNEMBED):]] = value
        else:
            converted[key] = value

    for prefix, parts in fused.items():
        if set(parts) != {"q", "k", "v"} or any(set(ab) != {"A", "B"} for ab in parts.values()):
            raise ValueError(f"{prefix} does not carry complete q, k, v adapters")
        ordered = [parts[name] for name in ("q", "k", "v")]
        a = np.concatenate([part["A"] for part in ordered], axis=0)
        b = np.zeros(
            (sum(part["B"].shape[0] for part in ordered), rank * len(ordered)),
            dtype=ordered[0]["B"].dtype,
        )
        row = 0
        for index, part in enumerate(ordered):
            rows = part["B"].shape[0]
            b[row:row + rows, index * rank:(index + 1) * rank] = part["B"]
            row += rows
        converted[f"{prefix}.in_proj_qkv.lora_A.weight"] = a
        converted[f"{prefix}.in_proj_qkv.lora_B.weight"] = b

    modules = sorted({key.split(".lora_")[0].rsplit(".", 1)[1] for key in converted})
    alpha = config["lora_alpha"]
    config.update(
        base_model_name_or_path=base_model,
        inference_mode=True,
        target_modules=modules,
        # The fused adapter has three times the rank; scaling alpha with it
        # keeps alpha / r, and so every delta, unchanged.
        rank_pattern={"in_proj_qkv": rank * 3} if fused else {},
        alpha_pattern={"in_proj_qkv": alpha * 3} if fused else {},
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    save_file({key: np.ascontiguousarray(value) for key, value in converted.items()}, str(out_dir / "adapter_model.safetensors"))
    (out_dir / "adapter_config.json").write_text(json.dumps(config, indent=2) + "\n")


def export(checkpoint: str, name: str, raw_dir: Path) -> dict:
    import tinker

    service = tinker.ServiceClient()
    rest = service.create_rest_client()
    info = rest.get_weights_info_by_tinker_path(checkpoint).result()
    training = service.create_training_client_from_state(checkpoint)
    saved = training.save_weights_external(name).result()
    urls = rest.get_external_weights_urls(saved.path).result().urls
    raw_dir.mkdir(parents=True, exist_ok=True)
    for relative, url in sorted(urls.items()):
        target = raw_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as response, target.open("wb") as handle:
            while chunk := response.read(1 << 20):
                handle.write(chunk)
    return {
        "source": checkpoint,
        "externalWeights": saved.path,
        "baseModel": info.base_model,
        "loraRank": info.lora_rank,
        "files": sorted(urls),
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", help="tinker:// path of a save_state checkpoint")
    parser.add_argument("--name", help="name for the external weights checkpoint")
    parser.add_argument("--base", required=True, help="HF base model id the adapter applies to")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    raw_dir = args.out / "tinker"
    if (raw_dir / "adapter_model.safetensors").exists():
        manifest = json.loads((args.out / "tinker-export.json").read_text())
    else:
        if not (args.checkpoint and args.name):
            raise SystemExit("--checkpoint and --name are required for a fresh export")
        manifest = export(args.checkpoint, args.name, raw_dir)
        (args.out / "tinker-export.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if manifest["baseModel"] != args.base:
        raise SystemExit(f"checkpoint base {manifest['baseModel']} is not {args.base}")
    to_peft_adapter(raw_dir, args.out, args.base)
    for name in ("adapter_config.json", "adapter_model.safetensors"):
        print(f"{name} sha256={sha256(args.out / name)}")


if __name__ == "__main__":
    main()
