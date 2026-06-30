# Routing Heuristics Research

Last updated: 2026-06-23.

This directory captures provider prompt/KV-cache behavior that matters for routing-cost estimation. It is intended to support a calculator or graphing tool that compares continuing on a cached model against switching to another model with some or all context cold.

## Contents

- [providers/openai-prompt-caching.md](providers/openai-prompt-caching.md) - OpenAI prompt caching mechanics, usage fields, pricing buckets, and known conflicts.
- [providers/anthropic-prompt-caching.md](providers/anthropic-prompt-caching.md) - Anthropic prompt caching mechanics, breakpoint rules, TTL rules, usage fields, pricing buckets, and known conflicts.
- [providers/baseten-model-api-caching.md](providers/baseten-model-api-caching.md) - Baseten Model API KV-cache pricing and what is publicly unknown for GLM 5.2, DeepSeek V4-Pro, and NVIDIA Nemotron 3 Ultra.
- [calculator-model.md](calculator-model.md) - Practical estimation model for routing graphs.
- [sources.md](sources.md) - Source index with evidence class and access date.

## High-Level Conclusions

OpenAI caching is automatic, prefix-based, and best-effort. Eligibility starts at 1024 input tokens, cached tokens advance in 128-token increments after that threshold, and the practical hit rate depends on exact prefix stability, cache retention, backend routing locality, and truncation/compaction behavior. The calculator should compute OpenAI cost from returned `cached_tokens` when telemetry exists, and should treat forward estimates as probabilistic upper bounds rather than guarantees. Sources: [OAI-PC], [OAI-BLOG], [OAI-COOKBOOK], [OAI-REALTIME-COSTS].

Anthropic caching is explicit or request-level automatic through `cache_control`. It has provider-defined billing buckets for base input, 5-minute writes, 1-hour writes, reads/refreshes, and output. The calculator can model Anthropic more deterministically than OpenAI if it knows breakpoint placement, prefix token counts, TTL choice, and whether the previous cached breakpoint is within the 20-block lookback window. Anthropic cache diagnostics can help explain misses by comparing consecutive request fingerprints. Sources: [ANTH-PC], [ANTH-DIAG], [ANTH-RATE].

Baseten Model APIs expose discounted cached-input pricing for the requested hosted models, and Baseten says every Model API request participates automatically with no opt-in flag. Baseten's API reference now gives concrete usage fields for Chat Completions and Messages beta, but public docs still do not publish the exact cache key, TTL, minimum prefix length, granularity, eviction policy, or hit determinism. The calculator should use observed cached-token telemetry when available and otherwise expose Baseten cache-hit assumptions as user-tunable heuristics. Sources: [BASE-MODEL-APIS], [BASE-CHAT-REF], [BASE-MESSAGES-REF], [BASE-CHANGELOG], [BASE-BIS].

Cache state should be treated as provider, endpoint, model, organization/workspace, region, and retention-policy scoped unless a provider explicitly documents broader reuse. No source found documents cache portability across OpenAI, Anthropic, and Baseten, so switching providers should be modeled as cold for the target provider. Sources: [OAI-PC], [ANTH-PC], [BASE-MODEL-APIS].

## Immediate Implementation Guidance

1. Prefer telemetry-first accounting. If an API response includes cached-token usage fields, calculate cost from those fields instead of re-estimating cache hits.
2. Keep provider-specific estimators separate. OpenAI, Anthropic, and Baseten have materially different controls and observability.
3. Make unknowns explicit in UI. For Baseten, show "provider-published price, provider-undocumented hit mechanics" instead of a fake deterministic prediction.
4. Model switching as cold unless the same provider explicitly documents cache reuse across the exact switch.
5. Store enough request-shape metadata for later estimation: provider, model, endpoint/API shape, retention mode, cache key or breakpoint placement, message/block token boundaries, tool/schema hashes, and observed usage fields.

## Source Labels

The provider documents use short source labels such as `[OAI-PC]`. Full URLs and notes are in [sources.md](sources.md).
