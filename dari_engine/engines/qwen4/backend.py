"""Qwen4-35B-A3B from the MLX community's 4-bit repository, on the Qwen4
Metal engine. List/show never load Metal."""

import json
import os
from pathlib import Path

from huggingface_hub import snapshot_download
from huggingface_hub.errors import LocalEntryNotFoundError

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
# The DFlash 2 draft model pulled with the target: RadixArk's, fine-tuned on
# agent turns and tool calls this checkpoint wrote itself.
DRAFT_REPOSITORY = "dari-ai/Qwen4-35B-A3B-DFlash2-Agent"
DRAFT_REVISION = "57c0159f6b42d36341993e28a529582dacae83ee"
DRAFT_FILES = ["config.json", "model.safetensors"]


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
    # QWEN4_DRAFT names another DFlash 2 draft model's directory (its
    # config.json and model.safetensors), or is empty for none.
    draft = os.environ.get("QWEN4_DRAFT")
    if draft is None:
        try:
            draft = draft_snapshot(install=False)
        except (LocalEntryNotFoundError, FileNotFoundError):
            # Only a --snapshot checkpoint gets here (resolve_snapshot checks
            # the draft): it serves without one until the model is pulled.
            draft = None
    return Runtime(snapshot, context_window, Path(draft) if draft else None)


def draft_snapshot(install):
    root = Path(
        snapshot_download(
            DRAFT_REPOSITORY,
            revision=DRAFT_REVISION,
            allow_patterns=DRAFT_FILES,
            local_files_only=not install,
            tqdm_class=PullProgress,
        )
    )
    for name in DRAFT_FILES:
        if not (root / name).is_file():
            raise FileNotFoundError(name)
    return root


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
    draft_snapshot(install)
    return root
