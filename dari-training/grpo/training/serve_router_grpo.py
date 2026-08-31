"""Serve the trainable router policy over the GRPO HTTP protocol."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any

import torch

from policy_requests import parse_sample_request, parse_update_request
from policy_runtime import GrpoPolicyConfig, GrpoPolicyRuntime


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument(
        "--reasoning-strength",
        default=None,
        choices=("low", "medium", "high", "xhigh"),
        help="Muse chat-template reasoning level; required for Muse models",
    )
    parser.add_argument("--resume-from-checkpoint", default=None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lr", type=float, default=1e-5)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--lora-alpha", type=int, default=64)
    parser.add_argument("--clip-epsilon", type=float, default=0.2)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--max-prompt-tokens", type=int, default=32768)
    parser.add_argument("--max-update-prompt-tokens", type=int, default=16384)
    parser.add_argument("--max-thinking-tokens", type=int, default=256)
    parser.add_argument("--max-sample-batch-size", type=int, default=8)
    parser.add_argument("--sample-batch-wait-ms", type=float, default=50.0)
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--update-batch-size", type=int, default=1)
    parser.add_argument("--update-batch-token-budget", type=int, default=0)
    return parser.parse_args()


def policy_config(args: argparse.Namespace) -> GrpoPolicyConfig:
    return GrpoPolicyConfig(
        output_dir=Path(args.out),
        model_name=args.model,
        reasoning_strength=args.reasoning_strength,
        resume_checkpoint=(
            Path(args.resume_from_checkpoint)
            if args.resume_from_checkpoint is not None
            else None
        ),
        learning_rate=args.lr,
        lora_r=args.lora_r,
        lora_alpha=args.lora_alpha,
        clip_epsilon=args.clip_epsilon,
        temperature=args.temperature,
        max_prompt_tokens=args.max_prompt_tokens,
        max_update_prompt_tokens=args.max_update_prompt_tokens,
        max_thinking_tokens=args.max_thinking_tokens,
        max_sample_batch_size=args.max_sample_batch_size,
        sample_batch_wait_seconds=args.sample_batch_wait_ms / 1000.0,
        max_grad_norm=args.max_grad_norm,
        seed=args.seed,
        update_batch_size=args.update_batch_size,
        update_batch_token_budget=args.update_batch_token_budget,
    )


class PolicyHandler(BaseHTTPRequestHandler):
    runtime: GrpoPolicyRuntime
    max_body_bytes = 256 * 1024 * 1024

    def do_POST(self) -> None:
        try:
            body = self._read_json()
            response = self._dispatch(body)
            self._write_json(200, response)
        except (ValueError, KeyError, TypeError) as error:
            self._write_json(400, {"error": str(error)})
        except Exception as error:
            self._write_json(500, {"error": f"{type(error).__name__}: {error}"})

    def _dispatch(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.path == "/health":
            return self.runtime.health()
        if self.path == "/sample":
            return self.runtime.sample(parse_sample_request(body))
        if self.path == "/update":
            return self.runtime.update(parse_update_request(body))
        raise ValueError(f"unknown policy endpoint: {self.path}")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length < 0 or length > self.max_body_bytes:
            raise ValueError("request body is too large")
        parsed = json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(parsed, dict):
            raise ValueError("request body must be a JSON object")
        return parsed

    def _write_json(self, status: int, value: dict[str, Any]) -> None:
        encoded = json.dumps(value, separators=(",", ":")).encode("utf8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"policy-server {self.address_string()} {format % args}", flush=True)


def main() -> None:
    args = parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("GRPO policy serving requires CUDA")
    runtime = GrpoPolicyRuntime(policy_config(args))
    PolicyHandler.runtime = runtime
    # Threaded so concurrent trajectories' `/sample` calls are in flight at the
    # same time; the runtime coalesces whatever overlaps into one decode.
    server = ThreadingHTTPServer((args.host, args.port), PolicyHandler)
    print(
        json.dumps(
            {
                "kind": "grpo_policy_server_started",
                "host": args.host,
                "port": args.port,
                **runtime.health(),
            }
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
