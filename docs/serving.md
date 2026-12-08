# Serving Details

## Chat Endpoint and Tools

The chat endpoint accepts OpenAI function declarations and `tool_choice: auto` (default) or `none`. It returns validated calls with IDs, including multiple calls in one turn. Send each result back with role `tool` and the matching `tool_call_id`. An incomplete or undeclared call is never sent for execution. Forced tool choice and multimodal tool results are not supported.

User and tool messages may carry images as `image_url` parts with base64 data URLs; the checkpoint's own vision tower encodes them, one prompt token per 40px square, and images whose longer side exceeds 4,096px are shrunk to it.

A request without `temperature` samples at the publisher's `generation_config.json` temperature (1.0); greedy decoding repeats itself on long agent turns.

## Context Window

Pass `--context-window` at startup, for example `./dari-inference --context-window 100000`. The server enforces the checkpoint's maximum and reports its default `context_window` at `GET /v1/models`. A request's output budget is capped at the room its prompt leaves; only a prompt that fills the window is refused. The official-weight benchmarks on the M4 Pro cover up to 50,000 tokens; a larger setting is not a guarantee it will fit in memory.

## Prefix Caching

The server retains model state in memory across requests; clients still send the full conversation. Inspect `usage.prompt_tokens_details.cached_tokens` to see how many input tokens skipped prefill. For streaming, request `stream_options: {"include_usage": true}`. The total prompt count still includes cached input.

One active conversation is retained, with checkpoints at the decoded tip, the original prompt, and a preceding prefill boundary when available. Only exact token prefixes are reused. This lets a tool result reuse the previous prompt even if Pi reformats the assistant’s tool call. An edit before all retained checkpoints, switching to an unrelated prompt, or restarting the process causes a cold prefill. No cache is written to disk.

## Speculative Decoding

The checkpoint ships a draft head (`mtp.safetensors`, fetched by `install` and `pull`). Each round it proposes up to seven tokens from the target's hidden states, and the target checks them in one forward pass: it keeps the proposals that match its own choice, then adds its next token. Greedy output follows the target's own choices, except where batched and single-token kernels round a near-tie differently; sampling uses rejection sampling, so the output distribution is the target's.

The server picks each round's draft depth from measured round times and acceptance, so text the draft predicts well gets deeper proposals and long contexts get shallower ones. A client that stops mid-round keeps a prefix cache that matches exactly what it received.

## Qwen4-35B-A3B

`qwen4-35b-a3b` runs Qwen4-35B-A3B on its own Metal engine (`dari_engine/engines/qwen4/`) from the [MLX Community 4-bit repository](https://huggingface.co/mlx-community/Qwen4-35B-A3B-oQ4e-mtp/tree/b2ba2a33a33b9885ec2795ad418bcf54735499d1) (35 GB download, about 25 GB of memory at an 8K context). `pull`, `run`, `list`, `show` and `dari pi --local qwen4-35b-a3b` work as for Inkling; it needs a Mac with 36 GB or more.

- **Text only.** Image parts are refused.
- **Sampling.** Without `temperature` (or at 0) a request decodes the most likely token; above 0 it draws from the 20 likeliest tokens narrowed to a 0.95 nucleus (`top_p` and `top_k` in requests are not read). Each round verifies up to three tokens from the checkpoint's draft head (the publisher's weights of 2026-12-07), as many as the head is sure of: one on most prose, three on tool calls and lists. A draft is kept where it equals the round's draw, which keeps the output distribution the target's. Greedy output is that of one token at a time up to rounding.
- **Draft model.** With `QWEN4_DRAFT` set to the directory of a DFlash 2 draft model for this checkpoint (`config.json` and `model.safetensors` in the layout of [RadixArk/Qwen4-35B-A3B-Dflash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2), which carries no license: fetch it yourself if its terms suit you), a round can draft a block of seven tokens instead and verify as many of them as the draft is sure of. The engine keeps both drafts and gives each round to the one that has lately yielded more tokens a second: the draft model on code and lists, the head on tool calls and most prose. The text is the same either way. An M5 Pro decodes code at 125 tokens a second instead of 90 and a numbered list at 155 instead of 100; an M4 Pro at 88 instead of 66 and 101 instead of 74; prose and an agent's short tool calls stay within 3% of the head alone (`experiments/qwen4_dflash_decode.py`). The draft model takes 0.9 GB of memory, a 4-bit copy of the vocabulary head that scores its drafts included.
- **Precision.** The weights are the repository's, with two trades for speed, each measured on the likelihood of the true next token over code and prose. The DeltaNet projections and the shared expert are re-rounded from 8 to 4 bits at load: a token reads 0.5 GB less and the likelihood does not move (-0.2% +- 0.2% and +0.1% +- 0.2% over 30,480 positions; `QWEN4_NARROW=0` keeps them). New tokens read 17 or more at a time (a prompt, a tool result) are read in half precision, 20% faster on an M4 Pro and 2.4 times as fast on an M5 Pro, and the likelihood does not move (-0.1% +- 0.2% over 18,944 positions; `QWEN4_PREFILL_FAST=0` turns it off); decoding stays in single precision everywhere.
- **Chat format.** Prompts render exactly as the publisher's `encoding_qwen4.py` (`tests/test_qwen4_chat.py`). Without `reasoning_effort` the model answers without reasoning; `low`, `medium` (the checkpoint's `high`), `high` and `xhigh` let it reason first, streamed as `reasoning_content`. Function tools work as for Inkling: calls are validated against the declared tools, string parameters stay strings and other values parse as JSON.
- **Prefix cache.** The engine keeps the state of the last request: a prompt that begins with exactly the tokens it has read (the next turn of an agent loop) reads only the new tokens, and `cached_tokens` says how many. It also keeps the state after the system messages and tools when they run to 1,024 tokens or more (for the last two such openings), so another conversation with the same ones (a subagent, a title request, a new session) reads only what follows them, and the states of the conversations before the current one (two, or one on a Mac under 44 GB), so a main conversation and its side requests can take turns. Any other prompt reads everything, at roughly 590 tokens a second on an M4 Pro, 770 on an M3 Max and 1,600 on an M5 Pro.
