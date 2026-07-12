import {
  openAIResponsesOutputItems,
  openAIResponsesRouting,
  openAIResponsesUsage,
} from "./interaction/openai_responses_output";
import type { InteractionOutput } from "./interaction/types";
import type { ResolvedRouter, RoutingDecision } from "./types";

export function responsesResponse(args: {
  id: string;
  model: string;
  output: InteractionOutput;
  routing: RoutingDecision;
  conversationId?: string;
}): Record<string, unknown> {
  return {
    id: args.output.responseId ?? `resp_${args.id}`,
    object: "response",
    created_at: Math.floor(args.output.createdAtMs / 1000),
    status: "completed",
    model: args.model,
    output: openAIResponsesOutputItems(args.output),
    usage: openAIResponsesUsage(args.output),
    parallel_tool_calls: true,
    dari_routing: openAIResponsesRouting(args.routing, args.conversationId),
  };
}

export function codexModelsResponse(router?: Pick<ResolvedRouter, "enabled_models" | "routing_strategy" | "zdr">): Record<string, unknown> {
  const enabledModels = router?.enabled_models ?? [];
  const providers = Array.from(new Set(enabledModels.map((model) => model.split("/", 1)[0]).filter(Boolean))).sort();
  return {
    object: "list",
    data: [
      {
        id: "dari/routing",
        object: "model",
        created: 0,
        owned_by: "dari",
        slug: "dari/routing",
        display_name: "Dari Routing",
        description: "Routes Codex HTTP Responses requests through the configured Dari model router.",
        visibility: "list",
        supported_in_api: true,
        priority: 0,
        shell_type: "shell_command",
        input_modalities: ["text", "image"],
        supports_parallel_tool_calls: true,
        supports_search_tool: false,
        supports_reasoning_summaries: false,
        default_reasoning_summary: "none",
        support_verbosity: false,
        use_responses_lite: false,
        experimental_supported_tools: [],
        dari_capabilities: {
          enabled_models: enabledModels,
          providers,
          routing_strategy: router?.routing_strategy ?? null,
          zdr: router?.zdr === true,
          protocols: {
            openai_chat_completions: true,
            openai_responses_http: true,
            openai_responses_websocket: false,
            anthropic_messages: false,
          },
          state: {
            full_context_http: true,
            prompt_cache_key: true,
            previous_response_id: false,
          },
          tools: {
            local_function_tools: true,
            namespace_tools: true,
            hosted_web_search: false,
            hosted_image_generation: false,
            hosted_file_search: false,
            hosted_code_interpreter: false,
            hosted_computer_use: false,
            provider_hosted_mcp_call: false,
          },
        },
      },
    ],
  };
}
