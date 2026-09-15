# Deploy a frozen GRPO adapter to Hugging Face and Modal

This directory owns the inference-only deployment path for a frozen GRPO LoRA.
It is separate from `../training/modal_serve_router_grpo.py`, which is a
stateful training policy server.

The deployer performs one fail-closed workflow:

1. Validate the local adapter hash, base model, rank, alpha, inference mode, and
   target modules.
2. Create or inspect the configured Hugging Face model repository and require
   it to be private.
3. Upload only `adapter_config.json` and `adapter_model.safetensors`.
4. Resolve and re-download the immutable Hugging Face commit, then verify both
   files against the local checkpoint.
5. Bake those resolved bytes into the Modal image and deploy the configured app.
6. Write a manifest containing the artifact hashes, HF revision, Modal endpoint,
   and autoscaling configuration.

Modal does not receive an HF token. The OpenAI bearer secret is an existing
Modal secret and is not read, rotated, or written to the manifest. A CPU-only
gateway authenticates requests before invoking the GPU model, so unauthorized
requests cannot start a GPU.

## One-time setup

Authenticate the CLIs:

```bash
uvx hf auth login --force
uvx modal setup
```

Create the Modal API secret and model-cache volume once if they do not already
exist:

```bash
uvx modal secret create <secret-name> MODAL_OPENAI_API_KEY='<random-secret>'
uvx modal volume create <model-cache-volume>
```

The configured base-model revision must already be present in the cache volume.
The service deliberately loads the base in offline mode so an unreviewed model
revision cannot replace it during a cold start.

## Configure

Copy `config.example.json` outside the repository or create a reviewed config
for the deployment. All deployment identity and runtime choices are explicit:

- expected adapter hash, base model/revision, LoRA rank and alpha
- private HF repository and overwrite policy
- served OpenAI model ID and request limits
- Modal app, environment, secret, cache volume, GPU, and autoscaling
- pinned CUDA image and Python package versions

`service.imageInput` (optional) turns on request images: `{"maxImages": N,
"maxImageEdge": PIXELS}`. It requires a merged artifact built with
`merge_adapter.py --multimodal`, which keeps the base's vision tower; the
server refuses to start when the merge manifest and the config disagree. The
gateway then accepts `image_url` parts with base64 data URLs on user messages
(at most `maxImages` per request, each downscaled to `maxImageEdge` on its
longest edge before the vision encoder), and `/v1/models` advertises
`image_input: {"max_images": N}` so the routing backend attaches images only
for routers with `selector_image_input_enabled`. Without it the service keeps
the text-only contract and advertises `image_input: false`.

`gatewayTimeoutSeconds` must cover the configured GPU startup timeout plus one
GPU request-timeout window per gateway container. Each gateway container accepts
one request at a time, which gives every accepted scale-to-zero request enough
time to clear the single-GPU queue. The CPU gateway loads the pinned tokenizer
from the model-cache volume and rejects over-limit prompts before invoking the configured GPU.

HF privacy is not configurable: the deployer always requires a private model
repository. The two-file upload allowlist and pre-GPU authentication are also
fixed safety invariants.

## Deploy

From `dari-training/`:

```bash
bun run grpo:deploy-openai -- \
  --config /path/to/deployment.json \
  --checkpoint /path/to/checkpoint \
  --manifest /path/to/deployment-manifest.json \
  --yes
```

The equivalent direct command is:

```bash
uv run grpo/deploy/deploy_openai.py \
  --config /path/to/deployment.json \
  --checkpoint /path/to/checkpoint \
  --manifest /path/to/deployment-manifest.json \
  --yes
```

Validate local files and print the complete plan without contacting HF or
Modal:

```bash
bun run grpo:deploy-openai -- \
  --config /path/to/deployment.json \
  --checkpoint /path/to/checkpoint \
  --manifest /path/to/deployment-manifest.json \
  --dry-run
```

The command refuses to overwrite an existing manifest. If the configured HF
repo already contains a different adapter or unexpected non-metadata files, it
also refuses to continue unless `huggingFace.allowOverwrite` is explicitly set
to `true`. Explicit overwrite replaces the two adapter files and deletes those
unexpected files; `.gitattributes` and `README.md` are retained as HF metadata.

## API surface

The deployed endpoint implements the subset used by the router policy:

- `GET /v1/models`
- `POST /v1/chat/completions`
- non-streaming, temperature-zero generation with `n=1`
- strict `response_format.type=json_schema` with `properties.action.enum`
- optional `max_tokens`/`max_completion_tokens`, `logprobs`, and `top_logprobs`
- exact compact JSON action completion enforced by prefix token constraints

It is not a general-purpose OpenAI server: streaming, tools, arbitrary schemas,
and unconstrained text generation are intentionally unsupported. Unknown or
unsupported request fields fail explicitly instead of being ignored.

## Offline tests

```bash
python -m unittest discover -s grpo/deploy -p 'test_*.py'
```

Tests do not contact Hugging Face, Modal, or any paid service.

## Production promotion

Policy deployment and production traffic cutover are deliberately separate.
The manual `deploy-policy` workflow creates or updates the selected Modal app;
it does not change the routing backend's endpoint, model, or bearer token.

Deploy `dari-router-1.0` blue/green from its immutable Hugging Face revision:

```bash
gh workflow run deploy-policy.yml \
  -f target=prod \
  -f policy=dari-router-1-0 \
  -f adapter_revision=38e322da77e86d057e5c2f7d445e0f3ae4e66b39
```

Before dispatching, create the configured `dari-router-1-0-prod` Modal API
secret. The reviewed prod config keeps one GPU and one gateway warm, with a
two-container ceiling and an A100-80GB/H100 fallback. Verify authenticated
`/v1/models` and `/v1/chat/completions` against the new endpoint before any
traffic change.

Cutover happens through the GitHub `prod` environment values consumed by the
normal release deployment:

- `DARI_ROUTING_GRPO_POLICY_ENDPOINT` — the new Modal endpoint ending in `/v1`
- `DARI_ROUTING_GRPO_POLICY_MODEL` — `dari-router-1.0`
- `DARI_ROUTING_GRPO_POLICY_TOKEN` — the new Modal API secret value

Publish the normal production release only after all three values are staged.
Keep `router-slm-v3-prod` running through the observation window. Rollback is
to restore its endpoint, model, and token in the same GitHub environment and
publish the corresponding production release.
