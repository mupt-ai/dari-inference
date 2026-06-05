# Pi-AI MVP Feature Support

This note tracks the six OpenAI/OpenRouter-compatible fields we currently expect to include in the routing MVP:

- `tools`
- `tool_choice`
- `stop`
- `top_p`
- `frequency_penalty`
- `response_format`

The purpose is to separate three concerns:

1. What OpenRouter accepts at its public API.
2. What each upstream provider API supports natively.
3. What `packages/ai` currently maps, and what needs to be added.

## OpenRouter Behavior

OpenRouter exposes these fields through its OpenAI-compatible request surface.

| Field | OpenRouter behavior |
| --- | --- |
| `tools` | Uses OpenAI tool-calling request shape. OpenRouter says it transforms this for non-OpenAI providers. |
| `tool_choice` | Accepts string or object. Supports `none`, `auto`, `required`, and a specific OpenAI-style function choice. |
| `stop` | Optional array. Stops generation when the model encounters a listed sequence/token. |
| `top_p` | Sampling parameter. Provider/model support varies. |
| `frequency_penalty` | Sampling parameter. Provider/model support varies. |
| `response_format` | Supports JSON mode with `{ "type": "json_object" }`; structured outputs use `response_format` with JSON schema when supported. |

Important routing behavior:

- OpenRouter's default `provider.require_parameters` is `false`.
- With that default, providers that do not support all requested LLM parameters can still receive the request and ignore unknown parameters.
- With `provider.require_parameters: true`, OpenRouter only routes to providers that support all requested parameters.
- OpenRouter also notes that `tools` or `tool_choice` restrict routing to providers that support tool use.

Sources:

- OpenRouter parameters: https://openrouter.ai/docs/api/reference/parameters
- OpenRouter provider routing and `require_parameters`: https://openrouter.ai/docs/guides/routing/provider-selection
- OpenRouter Responses API: https://openrouter.ai/docs/api/api-reference/responses/create-responses

## Current Pi-AI Surface And Target Additions

Current `pi-ai` already has the core tool model:

```ts
export interface Tool<TParameters extends TSchema = TSchema> {
  name: string;
  description: string;
  parameters: TParameters;
}

export interface Context {
  systemPrompt?: string;
  messages: Message[];
  tools?: Tool[];
}
```

Implementation progress for the mupt `pi-ai` fork:

- `tool_choice`: implemented as `SimpleStreamOptions.toolChoice`.
- `stop`: implemented as `StreamOptions.stop`.
- `top_p`: implemented as `StreamOptions.topP`.
- `frequency_penalty`: implemented as `StreamOptions.frequencyPenalty`.
- `response_format`: implemented as `StreamOptions.responseFormat`.

These additions are published in `@mupt-ai/pi-ai@0.78.0-mupt.1`, and the routing Docker image installs that package directly. Agent-host API/worker images continue to use their existing shared pi-runtime package set.

Because the routing service uses the newer Pi package:

- `tools` can be wired in the router without changing `pi-ai`.
- `tool_choice` can be wired in the router through `SimpleStreamOptions.toolChoice`, with provider-specific restrictions for exact Google/Vertex function forcing.
- `stop` can be wired in the router through `StreamOptions.stop`, with explicit rejection for OpenAI Responses/Azure Responses.
- `top_p` can be wired in the router through `StreamOptions.topP`, with explicit rejection for Anthropic current Claude models.
- `frequency_penalty` can be wired in the router through `StreamOptions.frequencyPenalty`, with explicit rejection for adapters without a safe generic field.
- `response_format` can be wired in the router through `StreamOptions.responseFormat`, with explicit rejection for schema-only providers when `json_object` is requested.

## Adapter Support Matrix

Status meanings:

- `yes`: native upstream support exists and current `pi-ai` maps it.
- `needs pi`: upstream support exists but current `pi-ai` does not expose/map it.
- `conditional`: native support exists only for some modes, models, or adapter-specific shapes.
- `no`: no clear native equivalent for the adapter.
- `hold`: avoid public support for now.

| Pi API adapter | `tools` | `tool_choice` | `stop` | `top_p` | `frequency_penalty` | `response_format` |
| --- | --- | --- | --- | --- | --- | --- |
| `openai-completions` | yes | yes | needs pi | needs pi | needs pi | needs pi |
| `openai-responses` | yes | needs pi | no/unknown | needs pi | no | needs pi |
| `azure-openai-responses` | yes | needs pi | no/unknown | needs pi | no | needs pi |
| `openai-codex-responses` | yes/internal | hold | hold | hold | hold | hold |
| `anthropic-messages` | yes | yes | needs pi | conditional/hold | no | needs pi |
| `bedrock-converse-stream` | yes | yes | needs pi | needs pi | no | needs pi |
| `google-generative-ai` | yes | yes, limited | needs pi | needs pi | needs pi | needs pi |
| `google-vertex` | yes | yes, limited | needs pi | needs pi | needs pi | needs pi |
| `mistral-conversations` | yes | yes | needs pi | needs pi | needs pi | needs pi |

Current router policy is fail-loud by default. The table above is still useful as provider/API support documentation, but the implementation now treats unsupported selected-model combinations as request errors instead of silently forwarding fields that may be ignored upstream.

## Feature-by-Feature Findings

### `tools`

OpenRouter:

- Public shape follows OpenAI `tools`.
- For non-OpenAI providers, OpenRouter transforms the tool definitions into the provider's native shape.

Target mupt `pi-ai` addition:

- `Context.tools` exists.
- All main adapters either map `Context.tools` or have tool support:
  - OpenAI Chat Completions maps to `params.tools`.
  - OpenAI Responses and Azure OpenAI Responses map to Responses tools.
  - Anthropic maps to Messages `tools`.
  - Bedrock maps to `toolConfig.tools`.
  - Google and Vertex map to `config.tools`.
  - Mistral maps to `payload.tools`.
  - Codex Responses maps tools internally.

MVP decision:

- Include.
- Router work: convert OpenAI tool definitions into Pi `Tool[]`.
- No `pi-ai` package change is required for basic user-defined function tools.
- Be careful to exclude OpenRouter server tools/plugins from the generic MVP; those are not simple client tools.

### `tool_choice`

OpenRouter:

- Accepts `none`, `auto`, `required`, and a specific OpenAI function choice.
- Routes tool-choice requests only to providers that support tool use.

Target mupt `pi-ai` addition:

- `openai-completions`: supports `auto`, `none`, `required`, and specific function choice.
- `anthropic-messages`: supports `auto`, `any`, `none`, and specific `{ type: "tool", name }`.
- `bedrock-converse-stream`: supports `auto`, `any`, `none`, and specific `{ type: "tool", name }`.
- `google-generative-ai` and `google-vertex`: support `auto`, `none`, and `any`; no exact specific-tool mapping is currently exposed.
- `mistral-conversations`: supports `auto`, `none`, `any`, `required`, and specific function choice.
- `openai-responses` and `azure-openai-responses`: upstream OpenAI Responses supports `tool_choice`, but current `pi-ai` options do not expose it.
- `openai-codex-responses`: currently sets internal tool choice behavior; do not expose as generic public behavior yet.

MVP decision:

- Include, but as provider-conditional.
- Router mapping:
  - `auto` -> `auto` where supported.
  - `none` -> `none` where supported.
  - `required` -> `required` for OpenAI/Mistral, `any` for Anthropic/Bedrock/Google/Vertex.
  - specific OpenAI function choice -> direct for OpenAI/Mistral, `{ type: "tool", name }` for Anthropic/Bedrock.
  - specific tool choice for Google/Vertex should reject initially unless we add exact allowed-function mapping.
- `pi-ai` package work: add `toolChoice` to OpenAI Responses and Azure OpenAI Responses adapters if we want parity there.

### `stop`

OpenRouter:

- Public `stop` is an array.
- Stops generation when a listed sequence/token is encountered.

Upstream support:

- OpenAI Chat Completions: supports `stop`.
- OpenAI Responses: current OpenAI SDK type does not expose `stop` on `ResponseCreateParamsBase`; treat as unsupported/unknown.
- Azure OpenAI Responses: same as OpenAI Responses until verified.
- Anthropic Messages: supports `stop_sequences`.
- Bedrock Converse: supports `inferenceConfig.stopSequences`.
- Google GenAI/Vertex: supports `stopSequences`.
- Mistral Chat: supports `stop`.

Target mupt `pi-ai` addition:

- Exposes `StreamOptions.stop?: string | string[]`.
- Maps supported adapters to their native stop fields.
- Rejects OpenAI Responses and Azure Responses because the current SDK shape does not expose native stop sequences.

MVP decision:

- Include in `pi-ai` as `stop?: string | string[]`.
- Map where native support is clear:
  - OpenAI Chat: `stop`.
  - Anthropic: `stop_sequences`.
  - Bedrock: `inferenceConfig.stopSequences`.
  - Google/Vertex: `stopSequences`.
  - Mistral: `stop`.
- Reject for OpenAI Responses/Azure Responses unless current docs/SDK later show native support.

### `top_p`

OpenRouter:

- Public `top_p` sampling field.
- Provider/model support varies; use `require_parameters` for strict support.

Upstream support:

- OpenAI Chat Completions: supports `top_p`.
- OpenAI Responses: supports `top_p`.
- Azure OpenAI Responses: likely supports `top_p` if the Azure Responses endpoint mirrors OpenAI Responses, but verify against Azure docs before claiming broad support.
- Anthropic Messages: SDK exposes `top_p`, but notes it is deprecated/unsupported for models released after Claude Opus 4.6 except values >= 0.99 for compatibility. Treat as conditional/hold for current Claude models.
- Bedrock Converse: supports `inferenceConfig.topP`.
- Google GenAI/Vertex: supports `topP`.
- Mistral Chat: supports `topP`.

Target mupt `pi-ai` addition:

- Exposes `StreamOptions.topP?: number`.
- Maps supported adapters to their native top-p fields.
- Rejects Anthropic for current Claude models because Anthropic marks `top_p` deprecated/unsupported for newer models.

MVP decision:

- Include in `pi-ai` as `topP?: number`.
- Map for OpenAI Chat, OpenAI Responses, Bedrock, Google, Vertex, and Mistral.
- Hold or reject for Anthropic by default unless model compatibility says it is safe.
- Treat Azure Responses as yes only after explicit Azure validation.

### `frequency_penalty`

OpenRouter:

- Public `frequency_penalty` sampling field.
- Provider/model support varies; use `require_parameters` for strict support.

Upstream support:

- OpenAI Chat Completions: supports `frequency_penalty`.
- OpenAI Responses: current OpenAI Responses SDK type does not expose `frequency_penalty`; treat as unsupported.
- Azure OpenAI Responses: same unless Azure docs say otherwise.
- Anthropic Messages: no native frequency penalty field.
- Bedrock Converse: no base `InferenceConfiguration.frequencyPenalty`; individual models may have additional model-specific fields, but no generic Converse support.
- Google GenAI/Vertex: supports `frequencyPenalty`.
- Mistral Chat: supports `frequencyPenalty`.

Target mupt `pi-ai` addition:

- Exposes `StreamOptions.frequencyPenalty?: number`.
- Maps supported adapters to their native frequency penalty fields.
- Rejects OpenAI Responses, Azure Responses, Anthropic, and Bedrock because they do not expose a safe generic field.

MVP decision:

- Include in `pi-ai` as `frequencyPenalty?: number`, but adapter-conditional.
- Map for OpenAI Chat, Google, Vertex, and Mistral.
- Reject for OpenAI Responses, Azure Responses, Anthropic, and Bedrock unless a selected model/adapter has an explicit native mapping.

### `response_format`

OpenRouter:

- Supports `{ "type": "json_object" }` JSON mode.
- Supports structured outputs via `response_format` with JSON schema when the selected model/provider supports it.
- `provider.require_parameters: true` is especially important here because silently ignoring `response_format` breaks correctness.

Upstream support:

- OpenAI Chat Completions: supports `response_format` with text/json_object/json_schema shapes.
- OpenAI Responses: supports structured output through `text.format`, not `response_format`.
- Azure OpenAI Responses: likely follows OpenAI Responses but should be validated against Azure API version support.
- Anthropic Messages: supports structured output through `output_config.format` with JSON schema in current SDK. This is not exactly OpenAI `json_object`; it is schema-oriented.
- Bedrock Converse: current AWS SDK exposes `outputConfig.textFormat` with `json_schema` structure.
- Google GenAI/Vertex: supports `responseMimeType`, `responseSchema`, and `responseJsonSchema`. `responseSchema` requires a compatible MIME type such as `application/json`.
- Mistral Chat: supports `responseFormat` with `json_object` and `json_schema`.

Target mupt `pi-ai` addition:

- Exposes `StreamOptions.responseFormat`.
- Maps OpenAI Chat to `response_format`.
- Maps OpenAI Responses/Azure Responses to `text.format`.
- Maps Anthropic `json_schema` to `output_config.format`; rejects `json_object`.
- Maps Bedrock `json_schema` to `outputConfig.textFormat`; rejects `json_object`.
- Maps Google/Vertex `json_object` to `responseMimeType: "application/json"` and `json_schema` to `responseMimeType` plus `responseJsonSchema`.
- Maps Mistral to `responseFormat`.

MVP decision:

- Include in `pi-ai` as a typed `responseFormat`, not raw provider pass-through.
- Suggested Pi shape:

```ts
type ResponseFormat =
  | { type: "text" }
  | { type: "json_object" }
  | {
      type: "json_schema";
      jsonSchema: {
        name: string;
        schema: Record<string, unknown>;
        strict?: boolean;
        description?: string;
      };
    };
```

- Map:
  - OpenAI Chat: `response_format`.
  - OpenAI Responses/Azure Responses: `text.format`.
  - Anthropic: `output_config.format` for `json_schema`; reject exact `json_object` unless we add a schema or prompt-only compatibility path.
  - Bedrock: `outputConfig.textFormat` for `json_schema`; reject `json_object` unless a model-specific path is proven.
  - Google/Vertex: `responseMimeType: "application/json"` plus `responseSchema` or `responseJsonSchema`; `json_object` can map to MIME type only, with clear caveat that the prompt should request JSON.
  - Mistral: `responseFormat`.
- Router should reject strict structured output if selected adapter/model cannot enforce it.

## Implementation Implications

### Pi-AI package changes

Add shared options to `StreamOptions`:

```ts
stop?: string | string[];
topP?: number;
frequencyPenalty?: number;
responseFormat?: ResponseFormat;
```

Copy these through `buildBaseOptions()`.

Provider adapter work:

| Adapter | Work needed |
| --- | --- |
| `openai-completions` | Maps `stop`, `top_p`, `frequency_penalty`, `response_format`, and `tool_choice`. |
| `openai-responses` | Maps `top_p`, `text.format`, and `tool_choice`; rejects `stop` and `frequencyPenalty`. |
| `azure-openai-responses` | Maps `top_p`, `text.format`, and `tool_choice`; rejects `stop` and `frequencyPenalty`. |
| `anthropic-messages` | Maps `stop_sequences`, `tool_choice`, and `responseFormat: json_schema`; rejects `topP`, `frequencyPenalty`, and `responseFormat: json_object`. |
| `bedrock-converse-stream` | Maps `inferenceConfig.stopSequences`, `inferenceConfig.topP`, `toolConfig.toolChoice`, and `outputConfig.textFormat`; rejects `frequencyPenalty` and `responseFormat: json_object`. |
| `google-generative-ai` | Maps `stopSequences`, `topP`, `frequencyPenalty`, limited `toolChoice`, and response MIME/schema fields. |
| `google-vertex` | Same as Google GenAI. |
| `mistral-conversations` | Maps `stop`, `topP`, `frequencyPenalty`, `responseFormat`, and `toolChoice`. |

### Router changes

The router should not keep a single global deferred list for these fields after `pi-ai` support lands.

Instead:

- `tools`: supported.
- `tool_choice`: provider-conditional.
- `stop`: provider-conditional.
- `top_p`: provider-conditional.
- `frequency_penalty`: provider-conditional.
- `response_format`: provider-conditional and correctness-sensitive.

For unsupported adapter/field combinations:

- reject by default for behavior-changing fields
- allow ignore/warning only in explicit non-strict compatibility mode
- support `provider.require_parameters: true` as strict mode
- include field, selected model, selected Pi API adapter, and reason in error messages

Implemented MVP router behavior:

- `tools`: accepted only for OpenAI-compatible function tools.
- `tool_choice`: accepted, with selected-model restrictions. Specific forced tools are rejected for Google/Vertex if those adapters are exposed.
- `stop`: accepted except for `openai-responses` and `azure-openai-responses`.
- `top_p`: accepted except for `anthropic-messages`.
- `frequency_penalty`: accepted except for `openai-responses`, `azure-openai-responses`, `anthropic-messages`, and `bedrock-converse-stream`.
- `response_format`: accepts `text`, `json_object`, and `json_schema`; rejects `json_object` for Anthropic and Bedrock because those paths are schema-oriented.
- `parallel_tool_calls`: rejected for now.

Future routing-model behavior:

- For a direct model request, unsupported behavior-changing fields should continue to fail before provider execution.
- For `model: "dari/routing"` or another Dari-owned virtual routing model slug, requested fields should filter the candidate model list. If all candidates are incompatible, fail clearly before asking the routing model.
- This prevents a routing decision from switching a request to a model that ignores structured-output, sampling, or tool-choice requirements.

## Source Checklist

External docs checked:

- OpenRouter API parameters: https://openrouter.ai/docs/api/reference/parameters
- OpenRouter provider routing: https://openrouter.ai/docs/guides/routing/provider-selection
- OpenRouter Responses API: https://openrouter.ai/docs/api/api-reference/responses/create-responses
- OpenAI Chat Completions API: https://platform.openai.com/docs/api-reference/chat/create
- OpenAI Responses API: https://platform.openai.com/docs/api-reference/responses/create
- Anthropic Messages API / tool use docs: https://docs.claude.com/en/api/messages and https://docs.claude.com/en/docs/agents-and-tools/tool-use/overview
- Amazon Bedrock Converse API: https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html
- Amazon Bedrock InferenceConfiguration: https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_InferenceConfiguration.html
- Google GenAI `GenerateContentConfig`: https://googleapis.github.io/js-genai/release_docs/interfaces/types.GenerateContentConfig.html
- Vertex AI generation config/inference docs: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/model-reference/inference
- Mistral Chat API: https://docs.mistral.ai/api/endpoint/chat

Local code checked:

- `packages/ai/src/types.ts`
- `packages/ai/src/providers/simple-options.ts`
- `packages/ai/src/providers/openai-completions.ts`
- `packages/ai/src/providers/openai-responses.ts`
- `packages/ai/src/providers/azure-openai-responses.ts`
- `packages/ai/src/providers/anthropic.ts`
- `packages/ai/src/providers/amazon-bedrock.ts`
- `packages/ai/src/providers/google.ts`
- `packages/ai/src/providers/google-vertex.ts`
- `packages/ai/src/providers/mistral.ts`
- `packages/ai/src/providers/openai-codex-responses.ts`
- Installed SDK types for OpenAI, Anthropic, AWS Bedrock Runtime, Google GenAI, and Mistral.
