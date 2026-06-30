# Anthropic Prompt Caching

Last updated: 2026-06-23.

## Evidence Status

Primary behavior evidence comes from Anthropic's official prompt-caching docs, cache-diagnostics docs, and rate-limit docs. Public SDK files confirm generated request/usage field names. Public GitHub issues identify possible mismatches between documentation and observed API behavior, but they are not authoritative unless Anthropic resolves them. Sources: [ANTH-PC], [ANTH-DIAG], [ANTH-RATE], [ANTH-SDK-PY-MESSAGES], [ANTH-SDK-PY-CACHE], [ANTH-SDK-PY-USAGE], [ANTH-ISSUE-1194], [ANTH-ISSUE-1547].

## Mechanism

Anthropic prompt caching resumes from cached prefixes in the ordered request context. The cached prefix covers `tools`, then `system`, then `messages`, up to and including the block marked by `cache_control`. Source: [ANTH-PC].

Anthropic says prompt caching, both automatic and explicit, is supported on all active Claude models. Source: [ANTH-PC].

There are two enablement modes. Automatic caching adds one top-level `cache_control` field and Anthropic applies the breakpoint to the last cacheable block, moving it forward as a conversation grows. Explicit caching places `cache_control` directly on individual content blocks for finer control. Source: [ANTH-PC].

On a request with prompt caching enabled, Anthropic checks whether a prefix up to the requested breakpoint has been cached from a recent query. If found, it uses the cached version; otherwise it processes the full prefix and caches it once the response begins. Source: [ANTH-PC].

A new cache entry is not available until the first response begins. Parallel requests sent before the warm-up response starts should be modeled as cold, even if their prefixes are identical. Source: [ANTH-PC].

Prompt caching is ZDR eligible. Anthropic says raw prompt text and responses are not stored for prompt caching, and that KV cache representations plus cryptographic hashes are held in memory only and not stored at rest. Source: [ANTH-PC].

## Breakpoint And Lookback Rules

A cache write happens at the requested breakpoint. Anthropic's docs say marking a block with `cache_control` writes one cache entry for the cumulative prefix ending at that block, so changing any block at or before the breakpoint changes the cumulative hash. Source: [ANTH-PC].

On reads, Anthropic checks the prefix hash at the breakpoint. If no matching entry exists, it walks backward one block at a time looking for a prior cache entry. Source: [ANTH-PC].

The lookback window is 20 positions per breakpoint, counting the breakpoint itself as the first position. If the previous cached entry is more than 20 blocks behind, add another earlier breakpoint or model the request as missing that older entry. Source: [ANTH-PC].

Automatic caching consumes one of the four available breakpoint slots when combined with explicit block-level caching. If four explicit block-level breakpoints already exist, adding top-level automatic caching returns a 400 error. Source: [ANTH-PC].

If the last block already has explicit `cache_control` with the same TTL, automatic caching is a no-op. If the last block has explicit `cache_control` with a different TTL, Anthropic documents a 400 error. If the last block is not eligible, automatic caching walks backward to the nearest eligible block; if none exists, caching is skipped. Source: [ANTH-PC].

Automatic caching is available on the Claude API, Claude Platform on AWS, and Microsoft Foundry beta. Anthropic says Bedrock and Vertex AI do not support automatic caching, although explicit prompt caching may still be available on those platforms. Source: [ANTH-PC].

## Minimum Cacheable Prefix Length

On Claude API, Claude Platform on AWS, Vertex AI, and Microsoft Foundry beta, Anthropic currently documents the following minimum cacheable prompt lengths. Source: [ANTH-PC].

| Minimum | Models |
| ---: | --- |
| 512 tokens | Claude Fable 5, Claude Mythos 5 |
| 2048 tokens | Claude Mythos Preview, Claude Opus 4.7 |
| 4096 tokens | Claude Opus 4.6, Claude Opus 4.5 |
| 1024 tokens | Claude Opus 4.8, Claude Sonnet 4.6, Claude Sonnet 4.5, Claude Opus 4.1, Claude Opus 4, Claude Sonnet 4 |
| 4096 tokens | Claude Haiku 4.5 |
| 2048 tokens | Claude Haiku 3.5 |

For Amazon Bedrock, Anthropic documents a different minimum for Claude Fable 5 and Claude Mythos 5: 1024 tokens. Bedrock has platform-specific docs and field names, so do not blindly apply Claude API thresholds to Bedrock integrations. Source: [ANTH-PC].

If the marked prefix is shorter than the model/platform minimum, the request is processed without caching and no error is returned. Anthropic says to verify by checking whether both `cache_creation_input_tokens` and `cache_read_input_tokens` are zero. Source: [ANTH-PC].

## TTL And Retention

The default cache lifetime is 5 minutes. Anthropic says cache hits refresh the 5-minute cache at no additional cost. Source: [ANTH-PC].

Anthropic also supports a 1-hour cache by setting `cache_control` to `{ "type": "ephemeral", "ttl": "1h" }`. The generated Python SDK type exposes `ttl` values of `5m` and `1h`, defaulting to `5m`. Sources: [ANTH-PC], [ANTH-SDK-PY-CACHE].

The 1-hour cache costs more on write. Anthropic's official multipliers are: 5-minute writes cost 1.25 times base input, 1-hour writes cost 2 times base input, and reads/refreshes cost 0.1 times base input. Source: [ANTH-PC].

Mixed TTLs are allowed only when longer-TTL entries appear before shorter-TTL entries. Anthropic's billing model for mixed TTLs uses three prompt positions: highest cache hit `A`, highest 1-hour breakpoint after `A` as `B`, and final breakpoint `C`; it charges read tokens through `A`, 1-hour writes for `B - A`, and 5-minute writes for `C - B`. Source: [ANTH-PC].

Cached entries have a minimum lifetime of 5 minutes for standard cache or 1 hour for extended cache, after which they are promptly but not immediately deleted. Cache entries are isolated between organizations and, for Claude API, Claude Platform on AWS, and Microsoft Foundry beta, between workspaces in an organization. Source: [ANTH-PC].

Manual cache clearing is not documented as available. Model expiration by TTL and observed usage fields should drive calculator state. Source: [ANTH-PC].

## Token Accounting

Anthropic usage fields separate uncached input, cache creation, and cache reads. `input_tokens` represents tokens after the last cache breakpoint, not total request input tokens. Sources: [ANTH-PC], [ANTH-RATE].

In streaming responses, Anthropic says cache-performance usage appears in the `message_start` event. Source: [ANTH-PC].

Total input tokens for accounting are:

```text
total_input_tokens =
  cache_read_input_tokens
+ cache_creation_input_tokens
+ input_tokens
```

Sources: [ANTH-PC], [ANTH-RATE].

When 1-hour caching is active, Anthropic exposes a `cache_creation` breakdown with `ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens`; `cache_creation_input_tokens` is their sum. Source: [ANTH-PC].

The generated Anthropic Python SDK `Usage` type exposes `cache_creation`, `cache_creation_input_tokens`, `cache_read_input_tokens`, and `input_tokens`. Source: [ANTH-SDK-PY-USAGE].

For rate limits, Anthropic says most models count `input_tokens + cache_creation_input_tokens` toward ITPM, while cached read tokens do not. Claude Haiku 3.5 is documented as an exception whose cache reads count toward ITPM. Source: [ANTH-RATE].

Calculator formula for Anthropic:

```text
cost =
  input_tokens                         * base_input_rate
+ cache_creation.ephemeral_5m_tokens   * cache_write_5m_rate
+ cache_creation.ephemeral_1h_tokens   * cache_write_1h_rate
+ cache_read_input_tokens              * cache_read_rate
+ output_tokens                        * output_rate
```

Sources: [ANTH-PC], [ANTH-RATE].

## Cache Breakers

Anthropic documents a hierarchy of invalidation: changes to `tools` invalidate tool, system, and message caches; changes to `system` invalidate system and message caches; changes within messages affect message caches. Source: [ANTH-PC].

Anthropic specifically calls out tool definitions, web search, citations, speed settings, `tool_choice`, images, thinking parameters, and model-specific extended-thinking behavior as cache-affecting request changes. Source: [ANTH-PC].

For tool-use payloads, stable JSON serialization matters. Anthropic warns that languages with nondeterministic key order can produce tool-use blocks that break cache hits after JSON conversion. Source: [ANTH-PC].

## Pre-Warming

Anthropic supports pre-warming with `max_tokens: 0`, which writes cache entries at explicit breakpoints without generating output. It is preferred over a `max_tokens: 1` warm-up because it bills no output tokens and has unambiguous intent. Sources: [ANTH-PC], [ANTH-SDK-PY-MESSAGES].

`max_tokens: 0` is rejected with streaming, extended thinking, structured outputs, forced or any `tool_choice`, and Message Batches. Source: [ANTH-PC].

## Cache Diagnostics

Anthropic's cache diagnostics beta is directly useful for explaining unexpected cache misses. With beta header `cache-diagnosis-2026-04-07`, pass the previous response `id` as `diagnostics.previous_message_id`; Anthropic compares request fingerprints and reports where the prompt prefix first diverged. Source: [ANTH-DIAG].

Diagnostics compares request structure and is independent of whether the cache actually hit. The docs say to combine diagnostics with `usage.cache_read_input_tokens` when interpreting results. Source: [ANTH-DIAG].

Diagnostics is currently Claude API only and is not supported on Amazon Bedrock or Vertex AI. In streaming responses, diagnostics appears on the `message_start` event. Source: [ANTH-DIAG].

Diagnostics fingerprints contain hashes and token-count estimates rather than raw prompt content; Anthropic says they are scoped to organization and workspace and retained only for a limited time. Source: [ANTH-DIAG].

## Public Repo Findings And Conflicts

The generated Anthropic Python SDK exposes top-level `cache_control` on `MessageCreateParamsBase` and describes it as automatically applying a marker to the last cacheable block. Source: [ANTH-SDK-PY-MESSAGES].

The generated Anthropic Python SDK exposes `CacheControlEphemeralParam` with required `type: "ephemeral"` and optional `ttl: "5m" | "1h"`, defaulting to `5m`. Source: [ANTH-SDK-PY-CACHE].

GitHub issue 1194 reports an observed Sonnet 4.6 threshold of 2048 tokens despite docs listing 1024 tokens. Treat Anthropic's docs as authoritative for configuration, but instrument actual `cache_creation_input_tokens` and `cache_read_input_tokens` in production and surface unexpected zero-cache behavior. Sources: [ANTH-PC], [ANTH-ISSUE-1194].

GitHub issue 1547 reports server-side extra cache writes after an explicit system breakpoint, allegedly contradicting the docs' "one entry at the breakpoint" behavior. This issue was open when checked, so calculators should prefer actual usage fields for billing and avoid assuming requested breakpoints perfectly predict billed write buckets. Sources: [ANTH-PC], [ANTH-ISSUE-1547].

## Open Questions

- Anthropic's docs are strong enough for deterministic breakpoint simulation, but open issues show possible server-side behavior drift. Always reconcile estimates with response usage fields. Sources: [ANTH-PC], [ANTH-ISSUE-1194], [ANTH-ISSUE-1547].
- Platform differences matter. Bedrock and Vertex differ in automatic-caching support, and Bedrock can differ in minimums and field names. Source: [ANTH-PC].
- Model names and thresholds are temporally unstable; refresh the threshold table from Anthropic docs before shipping a hardcoded release. Source: [ANTH-PC].
