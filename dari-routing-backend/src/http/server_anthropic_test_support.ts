import {
  routerFetchMock,
  testModelConfig,
  testState,
} from "./server_test_fixture";

export const CLAUDE_CODE_CLIENT_HEADERS = {
  "user-agent": "claude-cli/2.1.225 (external, cli)",
  "x-app": "cli",
};

export function routeToClaude(
  resolveBodyCheck?: (body: Record<string, unknown>) => void,
  prefixHits:
    | Record<string, unknown>[]
    | ((body: Record<string, unknown>) => Record<string, unknown>[]) = [],
): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-sonnet-4-6",
        reasoning_effort: "high",
        reason: "reasoning and images",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck,
    resolveResponse: (body) => ({
      organization_id: "org_1",
      enabled_models: ["anthropic/claude-sonnet-4-6"],
      provider_keys: { anthropic: "sk-anthropic" },
      provider_key_sources: { anthropic: "user" },
      model_thinking_levels: { "anthropic/claude-sonnet-4-6": ["medium", "high"] },
      model_configs: {
        "anthropic/claude-sonnet-4-6": testModelConfig(
          "anthropic/claude-sonnet-4-6",
          { input: 3, output: 15 },
          ["medium", "high"],
        ),
      },
      evals: [],
      prefix_hits: typeof prefixHits === "function" ? prefixHits(body) : prefixHits,
    }),
  });
}
