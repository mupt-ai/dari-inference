# Serving Details

## Chat Endpoint and Tools

The chat endpoint accepts OpenAI function declarations and `tool_choice: auto` (default) or `none`. It returns validated calls with IDs, including multiple calls in one turn. Send each result back with role `tool` and the matching `tool_call_id`. An incomplete or undeclared call is never sent for execution. Forced tool choice and multimodal tool results are not supported.

User and tool messages may carry images as `image_url` parts with base64 data URLs; the checkpoint's own vision tower encodes them, one prompt token per 40px square, and images whose longer side exceeds 4,096px are shrunk to it.

A request without `temperature` samples at the publisher's `generation_config.json` temperature (1.0); greedy decoding repeats itself on long agent turns.

## Native API

`POST /api/generate` takes `prompt`; `POST /api/chat` takes `messages`. Both stream newline-delimited JSON by default. `num_ctx` overrides the server default for that request; `num_predict` caps output. These endpoints support text only: registry operations, Modelfiles, structured output, images, and native tool calls are not implemented. For function tools use `/v1/chat/completions`.

## Context Window

Pass `--context-window` at startup, for example `./dari-inference --context-window 100000`. The server enforces the checkpoint's maximum and reports its default `context_window` at `GET /v1/models`. A request's output budget is capped at the room its prompt leaves; only a prompt that fills the window is refused. The official-weight benchmarks on the M4 Pro cover up to 50,000 tokens; a larger setting is not a guarantee it will fit in memory.

## Prefix Caching

The server retains model state in memory across requests; clients still send the full conversation. Inspect `usage.prompt_tokens_details.cached_tokens` to see how many input tokens skipped prefill. For streaming, request `stream_options: {"include_usage": true}`. The total prompt count still includes cached input.

One active conversation is retained, with checkpoints at the decoded tip, the original prompt, and a preceding prefill boundary when available. Only exact token prefixes are reused. This lets a tool result reuse the previous prompt even if Pi reformats the assistant’s tool call. An edit before all retained checkpoints, switching to an unrelated prompt, or restarting the process causes a cold prefill. No cache is written to disk.

## Speculative Decoding

The checkpoint ships a draft head (`mtp.safetensors`, fetched by `install` and `pull`). Each round it proposes up to seven tokens from the target's hidden states, and the target checks them in one forward pass: it keeps the proposals that match its own choice, then adds its next token. Greedy output follows the target's own choices, except where batched and single-token kernels round a near-tie differently; sampling uses rejection sampling, so the output distribution is the target's.

The server picks each round's draft depth from measured round times and acceptance, so text the draft predicts well gets deeper proposals and long contexts get shallower ones. A client that stops mid-round keeps a prefix cache that matches exactly what it received.
