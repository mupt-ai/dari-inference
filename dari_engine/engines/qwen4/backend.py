"""Qwen4-35B-A3B from the MLX community's 4-bit repository, on the Qwen4
Metal engine. List/show never load Metal."""

import json
import os
from pathlib import Path

from huggingface_hub import snapshot_download

from ..inkling.backend import PullProgress

FAMILY = "qwen4"
ENGINE = "Dari Metal"
WEIGHT_FORMAT = "safetensors"
METADATA = [
    "config.json",
    "generation_config.json",
    "model.safetensors.index.json",
    "tiktoken.model",
    "tokenizer_config.json",
]


def max_context(snapshot):
    return json.loads((snapshot / "config.json").read_text())["text_config"][
        "max_position_embeddings"
    ]


def load(snapshot, context_window, weights="4bit"):
    import mlx.core as mx

    from .runtime import Runtime

    if weights != "4bit":
        raise SystemExit("Qwen4-35B-A3B ships one format: --weights 4bit")
    # Freed buffers of every size a growing context passes through otherwise
    # stay cached: 14 GB of them after a 3K prompt.
    mx.set_cache_limit(1 << 30)
    # A DFlash 2 draft model for this checkpoint, where the user has one: the
    # directory of its config.json and model.safetensors.
    draft = os.environ.get("QWEN4_DRAFT")
    return Runtime(snapshot, context_window, Path(draft) if draft else None)


def resolve_snapshot(model, install):
    def fetch(patterns):
        return Path(
            snapshot_download(
                model.repository,
                revision=model.revision,
                allow_patterns=patterns,
                local_files_only=not install,
                tqdm_class=PullProgress,
            )
        )

    root = fetch(METADATA)
    for name in METADATA:
        if not (root / name).is_file():
            raise FileNotFoundError(name)
    # The engine reads text weights and the draft head from every shard (and
    # skips the vision tower's tensors there).
    shards = sorted(
        set(
            json.loads((root / "model.safetensors.index.json").read_text())[
                "weight_map"
            ].values()
        )
    )
    if install:
        fetch(shards)
    for name in shards:
        if not (root / name).is_file():
            raise FileNotFoundError(name)
    return root
