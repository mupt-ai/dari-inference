"""Config-driven vLLM GRPO policy service deployed by deploy_openai.py."""

import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any
import uuid

import modal

from image_input import decode_images, image_token_budget, prompt_messages
from openai_contract import offered_actions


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
SERVICE = CONFIG["service"]
MODAL = CONFIG["modal"]
RUNTIME = CONFIG["runtime"]
RESOLVED = CONFIG["resolved"]
# None keeps the text-only contract; a dict carries max_images and
# max_image_edge for a multimodal merge.
IMAGE_INPUT = SERVICE.get("image_input")
ADAPTER_ROOT = Path(RESOLVED["adapter_dir"])
OPENAI_CONTRACT_PATH = Path(__file__).with_name("openai_contract.py")
IMAGE_INPUT_PATH = Path(__file__).with_name("image_input.py")
UPLOAD_FILES = ("adapter_config.json", "adapter_model.safetensors")
# Long enough for a full 4096-token thinking segment under load (~40 tok/s),
# and below the routing backend's policy timeout. Cold boots and container
# losses take minutes, so past this the caller gets a clean 503 and its LLM
# selector fallback takes over; Modal cancels the queued GPU input.
POLICY_WAIT_SECONDS = 120
CHAT_COMPLETION_FIELDS = {
    "logprobs",
    "max_completion_tokens",
    "max_tokens",
    "messages",
    "model",
    "n",
    "response_format",
    "stream",
    "temperature",
    "top_logprobs",
    "top_p",
}

model_cache_volume = modal.Volume.from_name(
    MODAL["model_cache_volume"],
    environment_name=MODAL["model_cache_environment"],
    create_if_missing=False,
)
api_secret = modal.Secret.from_name(
    MODAL["api_secret_name"],
    required_keys=["MODAL_OPENAI_API_KEY"],
)

gateway_image = (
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
    .add_local_file(
        str(OPENAI_CONTRACT_PATH),
        "/root/openai_contract.py",
        copy=True,
    )
    .add_local_file(
        str(IMAGE_INPUT_PATH),
        "/root/image_input.py",
        copy=True,
    )
)

vllm_image = (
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
    .add_local_file(
        str(OPENAI_CONTRACT_PATH),
        "/root/openai_contract.py",
        copy=True,
    )
    .add_local_file(
        str(IMAGE_INPUT_PATH),
        "/root/image_input.py",
        copy=True,
    )
)

app = modal.App(MODAL["app_name"])


def validate_request(body: dict[str, Any]) -> list[str]:
    unsupported = sorted(set(body) - CHAT_COMPLETION_FIELDS)
    if unsupported:
        raise ValueError(f"unsupported request fields: {unsupported}")
    stream = body.get("stream", False)
    if not isinstance(stream, bool):
        raise ValueError("stream must be a boolean")
    if stream:
        raise ValueError("streaming is not supported")
    if body.get("model") != SERVICE["served_model"]:
        raise LookupError("model not found")
    temperature = body.get("temperature", 0)
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise ValueError("temperature must be numeric")
    if temperature != 0:
        raise ValueError("only temperature=0 is supported")
    top_p = body.get("top_p", 1)
    if isinstance(top_p, bool) or not isinstance(top_p, (int, float)):
        raise ValueError("top_p must be numeric")
    if top_p != 1:
        raise ValueError("only top_p=1 is supported")
    n = body.get("n", 1)
    if isinstance(n, bool) or not isinstance(n, int) or n != 1:
        raise ValueError("only n=1 is supported")
    output_limit_fields = [
        field
        for field in ("max_tokens", "max_completion_tokens")
        if body.get(field) is not None
    ]
    if len(output_limit_fields) > 1:
        raise ValueError("use only one of max_tokens and max_completion_tokens")
    for field in output_limit_fields:
        value = body[field]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{field} must be a positive integer")
    logprobs = body.get("logprobs", False)
    if not isinstance(logprobs, bool):
        raise ValueError("logprobs must be a boolean")
    top_logprobs = body.get("top_logprobs", 0)
    if (
        isinstance(top_logprobs, bool)
        or not isinstance(top_logprobs, int)
        or not 0 <= top_logprobs <= 20
    ):
        raise ValueError("top_logprobs must be an integer from 0 to 20")
    if top_logprobs > 0 and not logprobs:
        raise ValueError("top_logprobs requires logprobs=true")
    # Message shape (and image count) is validated here; the template
    # messages and image payloads are rebuilt by the caller.
    prompt_messages(body.get("messages"), IMAGE_INPUT)
    return offered_actions(body, max_actions=SERVICE["max_actions"])


def action_completions(
    tokenizer: Any,
    actions: list[str],
    lease_turns: list[int] | None = None,
) -> tuple[list[str], list[list[int]]]:
    # Lease requests constrain over the full action x turns cross-product so
    # the sampled completion always carries a commitment from the offered menu.
    completions = (
        [json.dumps({"action": action}, separators=(",", ":")) for action in actions]
        if not lease_turns
        else [
            json.dumps({"action": action, "turns": turns}, separators=(",", ":"))
            for action in actions
            for turns in lease_turns
        ]
    )
    token_ids = [
        [
            int(token)
            for token in tokenizer.encode(
                completion,
                add_special_tokens=False,
            )
        ]
        for completion in completions
    ]
    if any(not tokens for tokens in token_ids) or len(
        {tuple(tokens) for tokens in token_ids}
    ) != len(token_ids):
        raise ValueError("action completions do not tokenize distinctly")
    return completions, token_ids


def validate_output_limit(body: dict[str, Any], choices: list[list[int]]) -> None:
    field = next(
        (
            field
            for field in ("max_tokens", "max_completion_tokens")
            if body.get(field) is not None
        ),
        None,
    )
    if field is None:
        return
    required_tokens = (
        max(len(choice) for choice in choices) + 1 + SERVICE["max_thinking_tokens"]
    )
    if body[field] < required_tokens:
        raise ValueError(f"{field} must be at least {required_tokens}")


def thinking_end_token_id(tokenizer: Any) -> int:
    token_id = tokenizer.convert_tokens_to_ids("</think>")
    if token_id is None or token_id == getattr(tokenizer, "unk_token_id", None):
        raise RuntimeError("tokenizer has no </think> token for the thinking budget")
    return int(token_id)


def validated_prompt_token_ids(
    tokenizer: Any,
    messages: list[dict[str, Any]],
) -> list[int]:
    template_kwargs: dict[str, Any] = {
        "tokenize": True,
        "add_generation_prompt": True,
        "enable_thinking": SERVICE["max_thinking_tokens"] > 0,
    }
    if SERVICE.get("reasoning_strength"):
        template_kwargs["reasoning_effort"] = SERVICE["reasoning_strength"]
    encoded = tokenizer.apply_chat_template(messages, **template_kwargs)
    if hasattr(encoded, "keys") and "input_ids" in encoded:
        encoded = encoded["input_ids"]
    if hasattr(encoded, "tolist"):
        encoded = encoded.tolist()
    if encoded and isinstance(encoded[0], list):
        encoded = encoded[0]
    prompt_ids = [int(token) for token in encoded]
    if not prompt_ids or len(prompt_ids) > SERVICE["max_prompt_tokens"]:
        raise ValueError(
            f"prompt has {len(prompt_ids)} tokens; "
            f"limit is {SERVICE['max_prompt_tokens']}"
        )
    return prompt_ids


_GPU_CLS_KWARGS = dict(
    # Fallback list: the scheduler takes the first type with capacity.
    gpu=MODAL["gpu"].split(","),
    min_containers=MODAL["gpu_min_containers"],
    max_containers=MODAL["gpu_max_containers"],
    scaledown_window=MODAL["gpu_scaledown_window_seconds"],
    startup_timeout=MODAL["gpu_startup_timeout_seconds"],
    timeout=MODAL["gpu_timeout_seconds"],
    ephemeral_disk=MODAL["gpu_ephemeral_disk_mib"],
    volumes={"/model-cache": model_cache_volume},
)


class VllmModel:
    """OpenAI-contract policy decisions served by vLLM over merged weights.

    The adapter is merged into the base ahead of time (merge_adapter.py):
    the hybrid-attention and MoE modules this policy adapts are outside what
    LoRA runtimes cover, and merged weights make the engine choice a pure
    serving decision. Thinking is greedy under the same budget-and-closer
    protocol; the action decodes via guided choice over the exact
    action x lease completion set.
    """

    @modal.enter()
    def load(self) -> None:
        import torch

        # Compiled graphs and autotuned kernels are architecture-specific:
        # an H100-built fp8 graph fails to load on A100 ("fp8e4nv not
        # supported in this architecture"), and vLLM then pays a failed
        # autotune before recompiling from scratch. Since the GPU is a
        # fallback list, key the caches on the capability of the GPU this
        # container actually landed on rather than a shared path.
        major, minor = torch.cuda.get_device_capability()
        cache_root = Path(f"/model-cache/runtime-cache/sm{major}{minor}")
        os.environ["VLLM_CACHE_ROOT"] = str(cache_root / "vllm")
        os.environ["TRITON_CACHE_DIR"] = str(cache_root / "triton")
        os.environ["TORCHINDUCTOR_CACHE_DIR"] = str(cache_root / "torchinductor")

        from transformers import AutoTokenizer
        from vllm import AsyncEngineArgs

        merged_dir = Path("/model-cache/merged") / ARTIFACT["merged_model_name"]
        manifest = json.loads((merged_dir / "merge-manifest.json").read_text())
        if manifest.get("merged_sha256") != ARTIFACT["expected_merged_sha256"]:
            raise RuntimeError(
                "merged model SHA-256 mismatch: "
                f"expected {ARTIFACT['expected_merged_sha256']}, "
                f"got {manifest.get('merged_sha256')}"
            )
        if manifest.get("base_revision") != ARTIFACT["base_revision"]:
            raise RuntimeError("merged model base revision does not match config")
        if bool(manifest.get("multimodal")) != (IMAGE_INPUT is not None):
            raise RuntimeError(
                "merged model multimodality does not match service.imageInput"
            )
        self.tokenizer = AutoTokenizer.from_pretrained(str(merged_dir))
        # Images expand into vision tokens after the gateway's text-token
        # check, so the window grows by the worst case per image.
        image_tokens = (
            IMAGE_INPUT["max_images"] * image_token_budget(IMAGE_INPUT["max_image_edge"])
            if IMAGE_INPUT
            else 0
        )
        # The async engine continuously batches concurrent decisions, trading
        # strict batch-of-1 reproducibility (near-tie greedy picks can depend
        # on co-batched traffic) for a several-fold throughput gain per GPU.
        # Consecutive lease decisions for one conversation share almost the
        # whole prompt, so prefix caching turns their prefill into an
        # incremental cost instead of re-processing the full context.
        self.engine = self.async_engine_class().from_engine_args(
            AsyncEngineArgs(
                model=str(merged_dir),
                quantization="fp8",
                max_model_len=SERVICE["max_prompt_tokens"]
                + SERVICE["max_thinking_tokens"]
                + image_tokens
                + 64,
                gpu_memory_utilization=0.92,
                enable_prefix_caching=True,
                # Modal caps this class at 32 concurrent inputs and each input
                # runs one sequence at a time, so the default 1024-seq batch
                # only inflates CUDA graph capture and warmup during cold boot.
                max_num_seqs=64,
                **(
                    {"limit_mm_per_prompt": {"image": IMAGE_INPUT["max_images"]}}
                    if IMAGE_INPUT
                    else {}
                ),
            )
        )
        self.merged_sha256 = manifest["merged_sha256"]

    @modal.exit()
    def stop_engine(self) -> None:
        # Without an explicit engine shutdown, SIGINT drains wedge on vLLM's
        # multiprocessing atexit join and Modal escalates to grace-period or
        # heartbeat-timeout kills (900s on 2026-08-03), stalling replacement.
        shutdown = getattr(getattr(self, "engine", None), "shutdown", None)
        if shutdown is not None:
            shutdown()

    @staticmethod
    def async_engine_class():
        """The continuously-batching engine across vLLM API generations."""
        try:
            from vllm.v1.engine.async_llm import AsyncLLM

            return AsyncLLM
        except ImportError:
            from vllm import AsyncLLMEngine

            return AsyncLLMEngine

    async def final_output(self, prompt_ids: list[int], params, images: list[Any]):
        from vllm import TokensPrompt

        # The chat template left one <|image_pad|> per picture in the token
        # prompt; vLLM's multimodal processor expands each into that image's
        # vision tokens, so the images ride along in placeholder order.
        prompt = (
            TokensPrompt(prompt_token_ids=prompt_ids, multi_modal_data={"image": images})
            if images
            else TokensPrompt(prompt_token_ids=prompt_ids)
        )
        final = None
        async for out in self.engine.generate(
            prompt,
            params,
            request_id=uuid.uuid4().hex,
        ):
            final = out
        if final is None:
            raise RuntimeError("vLLM generate produced no output")
        return final

    async def think(self, prompt_ids: list[int], images: list[Any]) -> list[int]:
        from vllm import SamplingParams

        budget = SERVICE["max_thinking_tokens"]
        if budget == 0:
            return []
        end_token_id = thinking_end_token_id(self.tokenizer)
        # Matching training, the closer is the only terminator: raw EOS is an
        # ordinary token during thinking, or forced closers would diverge.
        output = (
            await self.final_output(
                prompt_ids,
                SamplingParams(
                    temperature=0,
                    max_tokens=budget - 1,
                    stop_token_ids=[end_token_id],
                    ignore_eos=True,
                ),
                images,
            )
        ).outputs[0]
        produced = list(output.token_ids)
        if produced and produced[-1] == end_token_id:
            produced.pop()
        return produced + [end_token_id]

    @staticmethod
    def constrained_choice_kwargs(completions: list[str]) -> dict[str, Any]:
        """Constrain decoding to the completion set across vLLM API generations.

        vLLM renamed guided decoding to structured outputs; the old spelling is
        removed in current releases while older pins only have the old one.
        """
        try:
            from vllm.sampling_params import StructuredOutputsParams
        except ImportError:
            from vllm.sampling_params import GuidedDecodingParams

            return {"guided_decoding": GuidedDecodingParams(choice=completions)}
        return {"structured_outputs": StructuredOutputsParams(choice=completions)}

    @modal.method()
    async def complete(self, body: dict[str, Any]) -> dict[str, Any]:
        from vllm import SamplingParams

        actions, lease_turns = validate_request(body)
        completions, choices = action_completions(self.tokenizer, actions, lease_turns)
        validate_output_limit(body, choices)
        template_messages, image_payloads = prompt_messages(body["messages"], IMAGE_INPUT)
        prompt_ids = validated_prompt_token_ids(self.tokenizer, template_messages)
        images = (
            decode_images(image_payloads, IMAGE_INPUT["max_image_edge"])
            if image_payloads
            else []
        )
        started = time.perf_counter()
        thinking_ids = await self.think(prompt_ids, images)
        # Grammar-constrained decoding may emit non-canonical token splits
        # (digits one at a time), so the canonical choice length is not an
        # upper bound; the grammar itself terminates generation, the budget
        # only needs to never truncate mid-choice.
        action_request = await self.final_output(
            prompt_ids + thinking_ids,
            SamplingParams(
                temperature=0,
                max_tokens=2 * max(len(choice) for choice in choices) + 16,
                logprobs=max(1, int(body.get("top_logprobs", 0) or 0)),
                **self.constrained_choice_kwargs(completions),
            ),
            images,
        )
        action_output = action_request.outputs[0]
        # With images the engine's prompt is longer than the text tokens the
        # gateway counted; report what was actually prefilled.
        prompt_tokens = len(action_request.prompt_token_ids or prompt_ids) - len(
            thinking_ids
        )
        latency_ms = (time.perf_counter() - started) * 1000
        # A trailing EOS is transport framing, not part of the guided choice:
        # strip it before matching and before building content logprobs.
        visible_ids = list(action_output.token_ids)
        eos_token_id = self.tokenizer.eos_token_id
        if (
            eos_token_id is not None
            and visible_ids
            and visible_ids[-1] == eos_token_id
        ):
            visible_ids.pop()
        choice_text = self.tokenizer.decode(visible_ids, skip_special_tokens=False)
        try:
            choice_index = completions.index(choice_text)
        except ValueError:
            raise RuntimeError(
                f"guided decode escaped constrained choices: {choice_text!r}"
            ) from None
        generated_with_eos = list(visible_ids)
        if eos_token_id is not None and (
            not generated_with_eos or generated_with_eos[-1] != eos_token_id
        ):
            generated_with_eos.append(int(eos_token_id))

        top_logprobs = int(body.get("top_logprobs", 0) or 0)
        logprob_entries = []
        for index, token_id in enumerate(visible_ids):
            position = (action_output.logprobs or [])
            entry = position[index] if index < len(position) else {}
            chosen = entry.get(token_id)
            ranked = sorted(
                entry.items(), key=lambda pair: pair[1].logprob, reverse=True
            )
            top = [
                {
                    "token": self.tokenizer.decode([other_id], skip_special_tokens=False),
                    "bytes": list(
                        self.tokenizer.decode(
                            [other_id], skip_special_tokens=False
                        ).encode("utf-8")
                    ),
                    "logprob": float(other.logprob),
                }
                for other_id, other in ranked[:top_logprobs]
            ]
            token = self.tokenizer.decode([token_id], skip_special_tokens=False)
            logprob_entries.append(
                {
                    "token": token,
                    "bytes": list(token.encode("utf-8")),
                    "logprob": float(chosen.logprob) if chosen is not None else 0.0,
                    "top_logprobs": top,
                }
            )

        return {
            "id": f"chatcmpl-modal-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": SERVICE["served_model"],
            "system_fingerprint": (
                f"vllm-fp8:{ARTIFACT['base_revision'][:12]}:{self.merged_sha256[:12]}"
            ),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": completions[choice_index],
                        # The decoded thinking trace, in the field providers
                        # already use for it; callers that only read content
                        # are unaffected, and ops can see why the policy chose.
                        "reasoning_content": self.tokenizer.decode(
                            thinking_ids, skip_special_tokens=True
                        ),
                        "refusal": None,
                    },
                    "logprobs": (
                        {"content": logprob_entries}
                        if body.get("logprobs", False)
                        else None
                    ),
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": len(thinking_ids) + len(generated_with_eos),
                "total_tokens": prompt_tokens
                + len(thinking_ids)
                + len(generated_with_eos),
            },
            "x_modal": {
                "runtime": "vllm-fp8-merged",
                "model_revision": ARTIFACT["base_revision"],
                "adapter_sha256": ARTIFACT["expected_adapter_sha256"],
                "hf_adapter_revision": RESOLVED["hf_revision"],
                "prompt_token_ids_sha256": hashlib.sha256(
                    json.dumps(prompt_ids, separators=(",", ":")).encode()
                ).hexdigest(),
                "completion_token_ids": generated_with_eos,
                "thinking_tokens": len(thinking_ids),
                "images": len(images),
                "inference_latency_ms": latency_ms,
            },
        }


# The vLLM engine batches concurrent requests continuously, so the GPU
# class takes many inputs per container.
Model = app.cls(image=vllm_image, **_GPU_CLS_KWARGS)(
    modal.concurrent(max_inputs=32)(VllmModel)
)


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
    import asyncio
    import secrets

    from fastapi import FastAPI, HTTPException, Request
    from transformers import AutoTokenizer

    gateway_tokenizer = AutoTokenizer.from_pretrained(
        ARTIFACT["base_model"],
        revision=ARTIFACT["base_revision"],
        local_files_only=True,
    )
    web_app = FastAPI(title="GRPO NF4 OpenAI Service")

    def authorize(request: Request) -> None:
        expected = os.environ["MODAL_OPENAI_API_KEY"].encode()
        scheme, separator, provided = request.headers.get(
            "authorization", ""
        ).partition(" ")
        if (
            scheme != "Bearer"
            or not separator
            or not secrets.compare_digest(provided.encode(), expected)
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")

    @web_app.get("/health")
    async def health(request: Request):
        authorize(request)
        return {
            "status": "gateway_ready",
            "model": SERVICE["served_model"],
            "runtime": "vllm-fp8-merged",
            "model_revision": ARTIFACT["base_revision"],
            "adapter_sha256": ARTIFACT["expected_adapter_sha256"],
            "hf_adapter_revision": RESOLVED["hf_revision"],
        }

    @web_app.get("/v1/models")
    async def models(request: Request):
        authorize(request)
        return {
            "object": "list",
            "data": [
                {
                    "id": SERVICE["served_model"],
                    "object": "model",
                    "created": 0,
                    "owned_by": "private",
                    # The routing backend follows the deployed policy's
                    # protocol: true switches it to lease negotiation with
                    # its own constant menu.
                    "lease_protocol": bool(SERVICE.get("lease_protocol", False)),
                    # True switches the routing backend to cache-grouped
                    # action labels ("A:high"), which this adapter was trained on.
                    "cache_grouped_actions": bool(
                        SERVICE.get("cache_grouped_actions", False)
                    ),
                    # The trained lease menu; absent leaves the backend's own.
                    **(
                        {"lease_turns": list(SERVICE["lease_turns"])}
                        if SERVICE.get("lease_turns")
                        else {}
                    ),
                    # False keeps routers on placeholders; a limit lets the
                    # routing backend attach that many request images.
                    "image_input": (
                        {"max_images": IMAGE_INPUT["max_images"]} if IMAGE_INPUT else False
                    ),
                }
            ],
        }

    @web_app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        authorize(request)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="request body must be JSON",
            ) from None
        if not isinstance(body, dict):
            raise HTTPException(
                status_code=400, detail="request body must be an object"
            )
        try:
            actions, lease_turns = validate_request(body)
            _, choices = action_completions(gateway_tokenizer, actions, lease_turns)
            validate_output_limit(body, choices)
            template_messages, _ = prompt_messages(body["messages"], IMAGE_INPUT)
            validated_prompt_token_ids(gateway_tokenizer, template_messages)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        try:
            return await asyncio.wait_for(
                Model().complete.remote.aio(body),
                timeout=POLICY_WAIT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(
                status_code=503,
                detail=(
                    "policy worker did not answer within "
                    f"{POLICY_WAIT_SECONDS}s (cold boot or saturation)"
                ),
            ) from None
        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail=f"{type(error).__name__}: {error}",
            ) from error

    return web_app
