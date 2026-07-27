import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { RouterRequest } from "../src/lib/auth";
import { resolvedKeySourceLabel } from "../src/lib/providerKeySource";

mock.module("@/components/ui/button", () => ({
  Button: ({ children }: { children: ReactNode }) => <button>{children}</button>,
}));

mock.module("@/lib/api", () => ({
  apiFetchBlob: async () => new Blob([]),
}));

// Aliased imports must be mocked for bun to resolve them; keep the real
// labels so the rendered key source is the one users see.
mock.module("@/lib/providerKeySource", () => ({ resolvedKeySourceLabel }));

mock.module("@/lib/format", () => ({
  formatDateTime: (value: string) => value,
  formatDuration: (value: number | null) =>
    value === null ? "—" : `${value} ms`,
}));

function requestFixture(overrides: Partial<RouterRequest> = {}): RouterRequest {
  return {
    id: "rreq_1",
    api_key_id: null,
    attributed_user_id: null,
    routing_strategy: "slm",
    prefix_match_depth: null,
    prefix_warm_tokens: null,
    stream: false,
    zdr: false,
    status: "completed",
    error_code: null,
    error_message: null,
    message_count: 1,
    has_tools: false,
    request_metadata: {},
    selected_model: "anthropic/claude-sonnet-4-6",
    selected_provider: "anthropic",
    provider_key_source: "managed",
    selector: null,
    decision_details: {},
    provider: {
      stop_reason: "stop",
      usage: {
        input_tokens: 7,
        cache_read_tokens: 0,
        cache_write_tokens: 22564,
        output_tokens: 487,
        total_tokens: 23058,
        input_cost_usd: "0.000020",
        cache_read_cost_usd: "0",
        cache_write_cost_usd: "0.084614",
        output_cost_usd: "0.007300",
        total_cost_usd: "0.091934",
        pricing_known: true,
      },
    },
    stored_content: {
      client_request: false,
      client_response: false,
      selector_prompt: false,
      selector_output: false,
    },
    client_request_url: null,
    selector_latency_ms: null,
    provider_latency_ms: 1200,
    total_latency_ms: 1300,
    received_at: "2026-07-09T01:00:00Z",
    completed_at: "2026-07-09T01:00:01Z",
    created_at: "2026-07-09T01:00:00Z",
    ...overrides,
  };
}

test("renders cache cost components that explain provider usage total cost", async () => {
  const request = requestFixture();

  const { RouterRequestDetails } = await import(
    "../src/components/RouterRequestDetails"
  );
  const html = renderToStaticMarkup(<RouterRequestDetails request={request} />);

  expect(html).toContain("Input Cost");
  expect(html).toContain("Finetuned SLM Router");
  expect(html).toContain("Cache Read Cost");
  expect(html).toContain("Cache Write Cost");
  expect(html).toContain("Output Cost");
  expect(html).toContain("Total Cost");
  expect(html).toContain("$0.000020");
  expect(html).toContain("$0.000000");
  expect(html).toContain("$0.084614");
  expect(html).toContain("$0.007300");
  expect(html).toContain("$0.091934");
});

test("replaces internal routing fields with custom-strategy pruned models", async () => {
  const request = requestFixture({
    routing_strategy: "custom",
    prefix_match_depth: 3,
    prefix_warm_tokens: 24_000,
    selector: {
      model: "openai/gpt-5.6-luna",
      candidate_models: ["anthropic/claude-fable-5"],
      evals: [],
      cost_estimates: [],
      previous_model: "anthropic/claude-fable-5",
      reason: "The architecture rule matched.",
      usage: null,
    },
    decision_details: {
      strategy: "custom",
      custom_rules: {
        pruning: {
          pruned_candidates: [
            {
              model: "openai/gpt-5.6-sol",
              reasoning_effort: "high",
              fixed_turn_cost_usd: 0.02,
              savings_ratio: 0.05,
            },
          ],
        },
      },
    },
  });

  const { RouterRequestDetails } = await import(
    "../src/components/RouterRequestDetails"
  );
  const html = renderToStaticMarkup(<RouterRequestDetails request={request} />);

  expect(html).toContain("Warm Tokens");
  expect(html).toContain("24000");
  expect(html).toContain("Pruned Models");
  expect(html).toContain("openai/gpt-5.6-sol");
  expect(html).toContain("high");
  expect(html).toContain('class="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4"');
  expect(html).toContain('class="grid gap-2 text-xs sm:grid-cols-2"');
  expect(html).not.toContain("Selected Provider");
  expect(html).not.toContain("Prefix Match Depth");
  expect(html).not.toContain("Decision Details");
  expect(html).not.toContain("fixed_turn_cost_usd");
});

test("reads pruned models from the SLM candidate-pruning audit", async () => {
  const request = requestFixture({
    selector: {
      model: "openai/gpt-5.6-luna",
      candidate_models: ["openai/gpt-5.6-sol"],
      evals: [],
      cost_estimates: [],
      previous_model: "anthropic/claude-fable-5",
      reason: null,
      usage: null,
    },
    decision_details: {
      strategy: "slm",
      candidate_pruning: {
        pruned_candidates: [
          {
            model: "anthropic/claude-fable-5",
            reasoning_effort: "xhigh",
            fixed_turn_cost_usd: 0.4,
            savings_ratio: 0.02,
          },
        ],
      },
    },
  });

  const { RouterRequestDetails } = await import(
    "../src/components/RouterRequestDetails"
  );
  const html = renderToStaticMarkup(<RouterRequestDetails request={request} />);

  expect(html).toContain("Pruned Models");
  expect(html).toContain("anthropic/claude-fable-5");
  expect(html).toContain("xhigh");
});

test("names what served the request instead of the raw key source", async () => {
  const { RouterRequestDetails } = await import(
    "../src/components/RouterRequestDetails"
  );

  const managed = renderToStaticMarkup(
    <RouterRequestDetails request={requestFixture()} />,
  );
  expect(managed).toContain("Dari Managed");

  const subscription = renderToStaticMarkup(
    <RouterRequestDetails
      request={requestFixture({ provider_key_source: "subscription" })}
    />,
  );
  expect(subscription).toContain("Subscription");

  const unknown = renderToStaticMarkup(
    <RouterRequestDetails
      request={requestFixture({ provider_key_source: null })}
    />,
  );
  expect(unknown).not.toContain("Dari Managed");
});
