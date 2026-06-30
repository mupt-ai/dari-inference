# Sources

Last updated: 2026-06-23.

Source labels are used throughout this directory. "Primary" means provider-owned documentation, pricing, API reference, changelog, or official model page. "Public repo" means GitHub source or issue evidence. "Secondary" means non-provider material or DeepWiki summary over public repos.

## OpenAI

- `[OAI-PC]` Primary. OpenAI Prompt Caching Guide. https://developers.openai.com/api/docs/guides/prompt-caching. Accessed 2026-06-23. Used for automatic caching, exact-prefix matching, 1024-token eligibility, `prompt_cache_key`, retention policies, supported cacheable inputs, ZDR behavior, and best practices.
- `[OAI-BLOG]` Primary. OpenAI, "Prompt Caching in the API", 2024-10-01. https://openai.com/index/api-prompt-caching/. Accessed 2026-06-23. Used for longest-prefix behavior, 1024-token start, 128-token increments, usage examples, 5-10 minute inactivity retention, one-hour maximum, and org isolation.
- `[OAI-COOKBOOK]` Primary. OpenAI Cookbook, "Prompt Caching 201". https://developers.openai.com/cookbook/examples/prompt_caching_201. Accessed 2026-06-23. Used for `prompt_cache_key` locality, best-effort routing, roughly 15 RPM locality guidance, Responses vs Chat cache-utilization guidance, cache breakers, and extended-caching explanation.
- `[OAI-PRICING]` Primary. OpenAI Pricing. https://developers.openai.com/api/docs/pricing. Accessed 2026-06-23. Used for `Input`, `Cached input`, and `Output` pricing buckets, processing-tier differences, context-tier differences, and regional/data-residency uplift.
- `[OAI-FLEX]` Primary. OpenAI Flex processing guide. https://developers.openai.com/api/docs/guides/flex-processing. Accessed 2026-06-23. Used for Flex pricing interaction with Batch rates and prompt caching.
- `[OAI-REALTIME-COSTS]` Primary. OpenAI Realtime API managing costs guide. https://developers.openai.com/api/docs/guides/realtime-costs. Accessed 2026-06-23. Used for Realtime prompt-caching behavior, best-effort matching, and truncation impact.
- `[OAI-RESP-CREATE]` Primary. OpenAI Responses API create reference. https://developers.openai.com/api/reference/resources/responses/methods/create. Accessed 2026-06-23. Used for Responses request parameters and `usage.input_tokens_details.cached_tokens`.
- `[OAI-CHAT-CREATE]` Primary. OpenAI Chat Completions create reference. https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create. Accessed 2026-06-23. Used for Chat request parameters and `usage.prompt_tokens_details.cached_tokens`.
- `[OAI-SDK-PY-CHAT]` Public repo. OpenAI Python SDK Chat Completions create params. https://github.com/openai/openai-python/blob/main/src/openai/types/chat/completion_create_params.py. Accessed 2026-06-23. Used for generated `prompt_cache_key` and `prompt_cache_retention` schema evidence.
- `[OAI-SDK-PY-RESP]` Public repo. OpenAI Python SDK Responses create params. https://github.com/openai/openai-python/blob/main/src/openai/types/responses/response_create_params.py. Accessed 2026-06-23. Used for generated `prompt_cache_key` and `prompt_cache_retention` schema evidence.
- `[OAI-SDK-PY-USAGE]` Public repo. OpenAI Python SDK Responses usage type. https://github.com/openai/openai-python/blob/main/src/openai/types/responses/response_usage.py. Accessed 2026-06-23. Used for `input_tokens_details.cached_tokens`.
- `[OAI-SDK-PY-COMPLETION-USAGE]` Public repo. OpenAI Python SDK completion usage type. https://github.com/openai/openai-python/blob/main/src/openai/types/completion_usage.py. Accessed 2026-06-23. Used for `prompt_tokens_details.cached_tokens`.
- `[OAI-PY-ISSUE-2883]` Public repo. OpenAI Python issue 2883, `prompt_cache_retention` literal mismatch. https://github.com/openai/openai-python/issues/2883. Accessed 2026-06-23. Used only as a compatibility-conflict note.

## Anthropic

- `[ANTH-PC]` Primary. Anthropic Prompt Caching docs. https://platform.claude.com/docs/en/build-with-claude/prompt-caching. Accessed 2026-06-23. Used for automatic and explicit caching, full-prefix order, pricing multipliers, supported models, breakpoint and lookback rules, TTL rules, minimum token thresholds, usage fields, invalidation, pre-warming, privacy, and cache isolation.
- `[ANTH-DIAG]` Primary. Anthropic Cache diagnostics docs. https://platform.claude.com/docs/en/build-with-claude/cache-diagnostics. Accessed 2026-06-23. Used for beta diagnostics, previous response comparison, fingerprint retention, streaming diagnostics, and platform support.
- `[ANTH-RATE]` Primary. Anthropic Rate Limits docs. https://platform.claude.com/docs/en/api/rate-limits. Accessed 2026-06-23. Used for total input-token formula and ITPM treatment of cache reads and writes.
- `[ANTH-SDK-PY-MESSAGES]` Public repo. Anthropic Python SDK generated Messages create params. https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/types/message_create_params.py. Accessed 2026-06-23. Used for top-level `cache_control` and `max_tokens: 0` schema evidence.
- `[ANTH-SDK-PY-CACHE]` Public repo. Anthropic Python SDK `CacheControlEphemeralParam`. https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/types/cache_control_ephemeral_param.py. Accessed 2026-06-23. Used for `ttl: "5m" | "1h"` schema evidence.
- `[ANTH-SDK-PY-USAGE]` Public repo. Anthropic Python SDK usage type. https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/types/usage.py. Accessed 2026-06-23. Used for `cache_creation`, `cache_creation_input_tokens`, `cache_read_input_tokens`, and `input_tokens` schema evidence.
- `[ANTH-ISSUE-1194]` Public repo. Anthropic Python SDK issue 1194, observed Sonnet threshold mismatch. https://github.com/anthropics/anthropic-sdk-python/issues/1194. Accessed 2026-06-23. Used as an unresolved conflict report, not authoritative behavior.
- `[ANTH-ISSUE-1547]` Public repo. Anthropic Python SDK issue 1547, alleged extra cache writes past explicit breakpoint. https://github.com/anthropics/anthropic-sdk-python/issues/1547. Accessed 2026-06-23. Used as an unresolved conflict report, not authoritative behavior.

## Baseten

- `[BASE-MODEL-APIS]` Primary. Baseten Model APIs overview. https://docs.baseten.co/inference/model-apis/overview. Accessed 2026-06-23. Used for OpenAI-compatible endpoint positioning, per-token billing, cached input as prompt tokens served from KV cache, discounted cached input, and automatic participation with no opt-in flag.
- `[BASE-CHAT-REF]` Primary. Baseten Chat Completions API reference. https://docs.baseten.co/reference/inference-api/chat-completions. Accessed 2026-06-23. Used for `usage.prompt_tokens_details.cached_tokens`, streaming usage options, and Chat Completions schema.
- `[BASE-MESSAGES-REF]` Primary. Baseten Messages beta API reference. https://docs.baseten.co/reference/inference-api/messages. Accessed 2026-06-23. Used for Anthropic Messages beta status and `usage.cache_read_input_tokens`.
- `[BASE-CHANGELOG]` Primary. Baseten changelog, "Cache token pricing now available for Model APIs", 2026-04-16. https://www.baseten.co/resources/changelog/cache-token-pricing-for-model-apis/. Accessed 2026-06-23. Used for April 17, 2026 effective date, automatic cache pricing on Model APIs, all models except GPT-OSS, and claim that cached-token counts are visible in API responses.
- `[BASE-PRICING]` Primary. Baseten Pricing. https://www.baseten.co/pricing/. Accessed 2026-06-23. Used for requested model input/cache-input/output prices.
- `[BASE-BIS]` Primary. Baseten BIS-LLM advanced features. https://docs.baseten.co/engines/bis-llm/advanced-features. Accessed 2026-06-23. Used for KV-aware routing mechanics: tokenized prompt, radix tree over worker KV caches, cache-aware worker scoring, and load balancing.
- `[BASE-GLM52]` Primary. Baseten GLM 5.2 model page. https://www.baseten.co/library/glm-52/. Accessed 2026-06-23. Used for model-page evidence and response-sample conflict where `prompt_tokens_details` is null.
- `[BASE-GLM52-BLOG]` Primary. Baseten, "How we built the world's fastest API for GLM-5.2", 2026-06-23. https://www.baseten.co/blog/how-we-built-the-worlds-fastest-api-for-glm-52/. Accessed 2026-06-23. Used for Baseten serving-stack evidence around KV-aware routing, NVIDIA Dynamo, prefill-decode disaggregation, MTP, and NVFP4.
- `[BASE-DEEPSEEK-V4]` Primary. Baseten DeepSeek V4 model page. https://www.baseten.co/library/deepseek-v4/. Accessed 2026-06-23. Used for DeepSeek V4-Pro slug and model details.
- `[BASE-NEMOTRON-ULTRA]` Primary. Baseten NVIDIA Nemotron 3 Ultra model page. https://www.baseten.co/library/nvidia-nemotron-ultra/. Accessed 2026-06-23. Used for Nemotron 3 Ultra slug, model details, and streaming usage example options.

## Native Model Provider Cross-Checks

- `[ZAI-CACHE]` Primary. Z.ai Context Caching docs. https://docs.z.ai/guides/capabilities/cache. Accessed 2026-06-23. Used for GLM-native automatic context caching and `usage.prompt_tokens_details.cached_tokens`.
- `[ZAI-PRICING]` Primary. Z.ai Pricing. https://docs.z.ai/guides/overview/pricing. Accessed 2026-06-23. Used for GLM-5.2 native input/cached-input/output pricing.
- `[DEEPSEEK-CACHE]` Primary. DeepSeek Context Caching docs. https://api-docs.deepseek.com/guides/kv_cache. Accessed 2026-06-23. Used for DeepSeek-native disk cache rules, usage fields, best-effort construction, and expiration.
- `[DEEPSEEK-PRICING]` Primary. DeepSeek Pricing. https://api-docs.deepseek.com/quick_start/pricing. Accessed 2026-06-23. Used for native DeepSeek cache-hit/cache-miss pricing categories.
- `[NVIDIA-NEMOTRON-CARD]` Primary. NVIDIA Nemotron 3 Ultra model card. https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b/modelcard. Accessed 2026-06-23. Used for deployment-level NVFP4 KV caching context, not hosted API billing.

## Cross-Repo Search

- `[DEEPWIKI-SDKS]` Secondary. DeepWiki question over `openai/openai-python`, `openai/openai-node`, `anthropics/anthropic-sdk-python`, `anthropics/anthropic-sdk-typescript`, and `basetenlabs/truss`, run 2026-06-23. Search trace: https://deepwiki.com/search/for-promptkv-caching-related-a_e52cc197-8e57-4bcb-9ab7-a0aa76bdad36. Used only to identify where public repos expose generated fields and to confirm no public Baseten Truss evidence for Model API pricing/cache mechanics was surfaced. DeepWiki summaries were validated against primary docs or direct GitHub links before inclusion.
- `[DEEPWIKI-SDKS-2]` Secondary. Second DeepWiki question over `openai/openai-python`, `openai/openai-node`, `openai/openai-cookbook`, `anthropics/anthropic-sdk-python`, `anthropics/anthropic-sdk-typescript`, and `basetenlabs/truss`, run 2026-06-23. Search trace: https://deepwiki.com/search/secondpass-audit-for-promptkv_766b310b-4c4d-4f60-a6fe-2634384d7551. Used to identify direct SDK files and confirm the lack of public Baseten Truss serving-mechanics evidence.
