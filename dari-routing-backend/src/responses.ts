import {
  openAIResponsesOutputItems,
  openAIResponsesResponseId,
  openAIResponsesRouting,
  openAIResponsesTerminal,
  openAIResponsesUsage,
} from "./interaction/openai_responses_output";
import type { InteractionOutput, InteractionRequest } from "./interaction/types";
import type { ResolvedRouter, RoutingDecision } from "./types";

export function responsesResponse(args: {
  id: string;
  model: string;
  output: InteractionOutput;
  request: InteractionRequest;
  routing: RoutingDecision;
  conversationId?: string;
}): Record<string, unknown> {
  return {
    id: openAIResponsesResponseId(args.id),
    object: "response",
    created_at: Math.floor(args.output.createdAtMs / 1000),
    ...openAIResponsesTerminal(args.output),
    model: args.model,
    output: openAIResponsesOutputItems(args.output),
    usage: openAIResponsesUsage(args.output),
    parallel_tool_calls: args.request.parallelToolCalls ?? true,
    dari_routing: openAIResponsesRouting(args.routing, args.conversationId),
  };
}

const DEFAULT_CODEX_CONTEXT_WINDOW = 128_000;

function codexRouterContextWindow(router?: Pick<ResolvedRouter, "enabled_models" | "model_configs">): number {
  const windows = (router?.enabled_models ?? []).map((model) => {
    const configured = router?.model_configs?.[model]?.context_window;
    return typeof configured === "number" && Number.isFinite(configured) && configured > 0
      ? Math.floor(configured)
      : DEFAULT_CODEX_CONTEXT_WINDOW;
  });
  return windows.length > 0 ? Math.min(...windows) : DEFAULT_CODEX_CONTEXT_WINDOW;
}

export function codexModelsResponse(
  router: Pick<ResolvedRouter, "enabled_models" | "model_configs">,
  supportsImageInput: boolean
): Record<string, unknown> {
  const contextWindow = codexRouterContextWindow(router);
  return {
    models: [
      {
        slug: "dari/routing",
        display_name: "Dari Routing",
        description: "Routes Codex HTTP Responses requests through the configured Dari model router.",
        default_reasoning_level: null,
        supported_reasoning_levels: [],
        shell_type: "shell_command",
        visibility: "list",
        supported_in_api: true,
        priority: 0,
        additional_speed_tiers: [],
        service_tiers: [],
        default_service_tier: null,
        availability_nux: null,
        upgrade: null,
        base_instructions:
          "You are Codex, a coding agent. You and the user share one workspace, and your job is to collaborate with them until their goal is genuinely handled.",
        model_messages: null,
        include_skills_usage_instructions: false,
        // Codex 0.144 requires the legacy field; current main reads the renamed field below.
        supports_reasoning_summaries: false,
        supports_reasoning_summary_parameter: false,
        default_reasoning_summary: "none",
        support_verbosity: false,
        default_verbosity: null,
        apply_patch_tool_type: "freeform",
        web_search_tool_type: "text",
        truncation_policy: { mode: "tokens", limit: 10_000 },
        supports_parallel_tool_calls: true,
        supports_image_detail_original: false,
        context_window: contextWindow,
        max_context_window: contextWindow,
        auto_compact_token_limit: null,
        comp_hash: null,
        effective_context_window_percent: 95,
        experimental_supported_tools: [],
        input_modalities: supportsImageInput ? ["text", "image"] : ["text"],
        supports_search_tool: false,
        use_responses_lite: false,
        auto_review_model_override: null,
        tool_mode: null,
        multi_agent_version: null,
      },
    ],
  };
}
