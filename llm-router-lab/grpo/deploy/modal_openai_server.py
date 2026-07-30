"""Config-driven NF4 GRPO service deployed by deploy_openai.py."""

import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any
import uuid

import modal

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
ADAPTER_ROOT = Path(RESOLVED["adapter_dir"])
OPENAI_CONTRACT_PATH = Path(__file__).with_name("openai_contract.py")
UPLOAD_FILES = ("adapter_config.json", "adapter_model.safetensors")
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
    create_if_missing=False,
)
api_secret = modal.Secret.from_name(
    MODAL["api_secret_name"],
    required_keys=["MODAL_OPENAI_API_KEY"],
)

gpu_image = (
    modal.Image.from_registry(
        RUNTIME["cuda_image"],
        add_python=RUNTIME["python"],
    )
    .pip_install(
        requirement("accelerate", RUNTIME["accelerate"]),
        requirement("bitsandbytes", RUNTIME["bitsandbytes"]),
        requirement("peft", RUNTIME["peft"]),
        requirement("torch", RUNTIME["torch"]),
        requirement("transformers", RUNTIME["transformers"]),
    )
    .env(
        {
            "HF_HOME": "/model-cache/huggingface",
            "HF_HUB_OFFLINE": "1",
            "PYTHONPATH": "/root",
            "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "GRPO_MODAL_DEPLOY_CONFIG_JSON": DEPLOY_CONFIG_JSON,
        }
    )
    .add_local_file(
        str(ADAPTER_ROOT / UPLOAD_FILES[0]),
        f"/adapter/{UPLOAD_FILES[0]}",
        copy=True,
    )
    .add_local_file(
        str(ADAPTER_ROOT / UPLOAD_FILES[1]),
        f"/adapter/{UPLOAD_FILES[1]}",
        copy=True,
    )
    .add_local_file(
        str(OPENAI_CONTRACT_PATH),
        "/root/openai_contract.py",
        copy=True,
    )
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
    messages = body.get("messages")
    if (
        not isinstance(messages, list)
        or not messages
        or any(
            not isinstance(message, dict)
            or message.get("role") not in {"system", "user", "assistant"}
            or not isinstance(message.get("content"), str)
            for message in messages
        )
    ):
        raise ValueError("messages must contain string content")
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
    encoded = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=SERVICE["max_thinking_tokens"] > 0,
    )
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


@app.cls(
    image=gpu_image,
    gpu=MODAL["gpu"],
    min_containers=MODAL["gpu_min_containers"],
    max_containers=MODAL["gpu_max_containers"],
    scaledown_window=MODAL["gpu_scaledown_window_seconds"],
    startup_timeout=MODAL["gpu_startup_timeout_seconds"],
    timeout=MODAL["gpu_timeout_seconds"],
    ephemeral_disk=MODAL["gpu_ephemeral_disk_mib"],
    volumes={"/model-cache": model_cache_volume},
)
@modal.concurrent(max_inputs=1)
class Nf4Model:
    @modal.enter()
    def load(self) -> None:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        adapter_path = Path(f"/adapter/{UPLOAD_FILES[1]}")
        observed_sha = hashlib.sha256(adapter_path.read_bytes()).hexdigest()
        if observed_sha != ARTIFACT["expected_adapter_sha256"]:
            raise RuntimeError(
                "adapter SHA-256 mismatch: "
                f"expected {ARTIFACT['expected_adapter_sha256']}, got {observed_sha}"
            )
        adapter_config = json.loads(Path(f"/adapter/{UPLOAD_FILES[0]}").read_text())
        if (
            adapter_config.get("base_model_name_or_path") != ARTIFACT["base_model"]
            or adapter_config.get("r") != ARTIFACT["lora_rank"]
            or adapter_config.get("lora_alpha") != ARTIFACT["lora_alpha"]
        ):
            raise RuntimeError("adapter configuration does not match deployment config")

        self.tokenizer = AutoTokenizer.from_pretrained(
            ARTIFACT["base_model"],
            revision=ARTIFACT["base_revision"],
            local_files_only=True,
        )
        base_model = AutoModelForCausalLM.from_pretrained(
            ARTIFACT["base_model"],
            revision=ARTIFACT["base_revision"],
            local_files_only=True,
            dtype=torch.bfloat16,
            device_map="auto",
            quantization_config=BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_use_double_quant=True,
            ),
        )
        self.model = PeftModel.from_pretrained(
            base_model,
            "/adapter",
            is_trainable=False,
        )
        self.model.eval()
        self.model.config.use_cache = True
        if hasattr(self.model.config, "router_aux_loss_coef"):
            self.model.config.router_aux_loss_coef = 0.0
        self.adapter_sha256 = observed_sha
        self.device = next(self.model.parameters()).device

    def token_entry(
        self,
        token_id: int,
        logprob: float,
        top: list[dict[str, Any]],
    ) -> dict[str, Any]:
        token = self.tokenizer.decode([token_id], skip_special_tokens=False)
        return {
            "token": token,
            "bytes": list(token.encode("utf-8")),
            "logprob": logprob,
            "top_logprobs": top,
        }

    def think(self, prompt_ids: list[int], pad_token_id: int) -> list[int]:
        """Greedy thinking segment, always terminated by `</think>`.

        Mirrors training: free generation gets the budget minus one token and
        stops early on the closer, which is then appended either way, so the
        action is always sampled from a well-formed closed thinking block.
        """
        import torch

        budget = SERVICE["max_thinking_tokens"]
        if budget == 0:
            return []
        end_token_id = thinking_end_token_id(self.tokenizer)
        generated = self.model.generate(
            input_ids=torch.tensor([prompt_ids], dtype=torch.long, device=self.device),
            do_sample=False,
            max_new_tokens=budget - 1,
            eos_token_id=end_token_id,
            pad_token_id=pad_token_id,
            return_dict_in_generate=True,
            use_cache=True,
        )
        produced = [
            int(token) for token in generated.sequences[0, len(prompt_ids) :].tolist()
        ]
        if produced and produced[-1] == end_token_id:
            produced.pop()
        return produced + [end_token_id]

    @modal.method()
    def complete(self, body: dict[str, Any]) -> dict[str, Any]:
        import torch

        actions, lease_turns = validate_request(body)
        completions, choices = action_completions(self.tokenizer, actions, lease_turns)
        validate_output_limit(body, choices)
        prompt_ids = validated_prompt_token_ids(self.tokenizer, body["messages"])
        eos_token_id = self.tokenizer.eos_token_id
        if eos_token_id is None:
            raise RuntimeError("tokenizer has no eos token")
        pad_token_id = (
            self.tokenizer.pad_token_id
            if self.tokenizer.pad_token_id is not None
            else eos_token_id
        )
        started = time.perf_counter()
        # The thinking segment is internal to the policy: it conditions the
        # action and is never returned as message content, which stays the bare
        # action JSON the routing backend parses.
        thinking_ids = self.think(prompt_ids, pad_token_id)
        action_prompt = prompt_ids + thinking_ids
        prompt_length = len(action_prompt)

        def allowed_tokens(_batch_id: int, sequence: torch.Tensor) -> list[int]:
            prefix = sequence[prompt_length:].tolist()
            matching = [choice for choice in choices if prefix == choice[: len(prefix)]]
            if not matching:
                raise RuntimeError(f"generated prefix escaped choices: {prefix}")
            if any(len(choice) == len(prefix) for choice in matching):
                return [int(eos_token_id)]
            return sorted({choice[len(prefix)] for choice in matching})

        generated = self.model.generate(
            input_ids=torch.tensor([action_prompt], dtype=torch.long, device=self.device),
            do_sample=False,
            max_new_tokens=max(len(choice) for choice in choices) + 1,
            eos_token_id=eos_token_id,
            pad_token_id=pad_token_id,
            prefix_allowed_tokens_fn=allowed_tokens,
            return_dict_in_generate=True,
            output_scores=True,
            renormalize_logits=True,
            use_cache=True,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        generated_with_eos = [
            int(token) for token in generated.sequences[0, prompt_length:].tolist()
        ]
        visible_ids = list(generated_with_eos)
        if visible_ids and visible_ids[-1] == eos_token_id:
            visible_ids.pop()
        # Content logprobs cover visible JSON. Usage and diagnostics still count
        # the generated EOS token, matching the model's actual token work.

        try:
            choice_index = choices.index(visible_ids)
        except ValueError:
            raise RuntimeError(
                f"generation escaped constrained choices: {visible_ids}"
            ) from None

        if len(generated.scores) < len(visible_ids):
            raise RuntimeError(
                "generation did not return scores for every visible token"
            )
        top_logprobs = body.get("top_logprobs", 0)
        logprob_entries = []
        for index, token_id in enumerate(visible_ids):
            scores = generated.scores[index][0].float()
            probabilities = torch.log_softmax(scores, dim=-1)
            prefix = visible_ids[:index]
            allowed = allowed_tokens(0, torch.tensor(action_prompt + prefix))
            ranked = sorted(
                (
                    (allowed_id, float(probabilities[allowed_id]))
                    for allowed_id in allowed
                ),
                key=lambda pair: pair[1],
                reverse=True,
            )
            top = [
                {
                    "token": self.tokenizer.decode(
                        [allowed_id],
                        skip_special_tokens=False,
                    ),
                    "bytes": list(
                        self.tokenizer.decode(
                            [allowed_id],
                            skip_special_tokens=False,
                        ).encode("utf-8")
                    ),
                    "logprob": logprob,
                }
                for allowed_id, logprob in ranked[:top_logprobs]
            ]
            logprob_entries.append(
                self.token_entry(token_id, float(probabilities[token_id]), top)
            )

        return {
            "id": f"chatcmpl-modal-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": SERVICE["served_model"],
            "system_fingerprint": (
                f"nf4:{ARTIFACT['base_revision'][:12]}:{self.adapter_sha256[:12]}"
            ),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": completions[choice_index],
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
                "prompt_tokens": len(prompt_ids),
                # Thinking tokens are real decode work and real latency, so they
                # are billed as completion tokens even though only the action
                # JSON is visible in the message content.
                "completion_tokens": len(thinking_ids) + len(generated_with_eos),
                "total_tokens": len(prompt_ids)
                + len(thinking_ids)
                + len(generated_with_eos),
            },
            "x_modal": {
                "runtime": "transformers-bitsandbytes-nf4",
                "model_revision": ARTIFACT["base_revision"],
                "adapter_sha256": self.adapter_sha256,
                "hf_adapter_revision": RESOLVED["hf_revision"],
                "prompt_token_ids_sha256": hashlib.sha256(
                    json.dumps(prompt_ids, separators=(",", ":")).encode()
                ).hexdigest(),
                "completion_token_ids": generated_with_eos,
                "thinking_tokens": len(thinking_ids),
                "inference_latency_ms": latency_ms,
            },
        }


@app.function(
    image=gateway_image,
    secrets=[api_secret],
    min_containers=MODAL["gateway_min_containers"],
    max_containers=MODAL["gateway_max_containers"],
    scaledown_window=MODAL["gateway_scaledown_window_seconds"],
    timeout=MODAL["gateway_timeout_seconds"],
    volumes={"/model-cache": model_cache_volume},
)
@modal.concurrent(max_inputs=1)
@modal.asgi_app()
def web():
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
            "runtime": "transformers-bitsandbytes-nf4",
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
            validated_prompt_token_ids(gateway_tokenizer, body["messages"])
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        try:
            return await Nf4Model().complete.remote.aio(body)
        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail=f"{type(error).__name__}: {error}",
            ) from error

    return web_app
