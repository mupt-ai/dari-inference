import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { RouterRequest } from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: ({ children }: { children: ReactNode }) => <button>{children}</button>,
}));

mock.module("@/lib/api", () => ({
  apiFetchBlob: async () => new Blob([]),
}));

mock.module("@/lib/format", () => ({
  formatDateTime: (value: string) => value,
  formatDuration: (value: number | null) =>
    value === null ? "—" : `${value} ms`,
}));

test("renders cache cost components that explain provider usage total cost", async () => {
  const request: RouterRequest = {
    id: "rreq_1",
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
  };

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
