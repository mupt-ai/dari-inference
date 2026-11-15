import { afterEach, expect, test } from "bun:test";

import { boundedIngestBody, recordSubscriptionUsage } from "./hosted_platform";

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

const REQUEST_METADATA = {
  schema_version: 1,
  item_counts: {
    total: 2,
    message: 1,
    reasoning: 0,
    tool_call: 0,
    tool_result: 1,
    hosted_tool_call: 0,
    hosted_tool_result: 0,
  },
  message_role_counts: {
    system: 0,
    developer: 0,
    user: 1,
    assistant: 0,
  },
  tool_call_counts: {
    function: 0,
    custom: 0,
    hosted: 0,
  },
  declared_tool_counts: {
    total: 0,
    function: 0,
    custom: 0,
    hosted: 0,
  },
  item_content_modality_counts: {
    text: 2,
    image: 0,
  },
  continuation_state_counts: {
    total: 0,
    openai_reasoning: 0,
    anthropic_thinking: 0,
    anthropic_redacted_thinking: 0,
  },
  instructions_present: false,
  reasoning_history_present: false,
  prompt_cache_key_present: false,
  user_present: false,
  controls: {},
};

test("reports under the cap are sent unchanged", () => {
  const body = boundedIngestBody(payload(), 64 * 1024);
  expect(JSON.parse(body)).toEqual(payload());
});

test("oversized reports shed the request blob first", () => {
  const full = JSON.stringify(payload()).length;
  const body = boundedIngestBody(payload(), full - 1);
  const sent = JSON.parse(body);
  expect(sent.client_request_json).toBeNull();
  expect(sent.client_request_format).toBeNull();
  // Everything else survives intact.
  expect(sent.client_response_json).toBe("p".repeat(120));
  expect(sent.selector.prompt_json).toBe("s".repeat(120));
  expect(sent.prefix_match_depth).toBe(2);
  expect(sent.request_metadata).toEqual(REQUEST_METADATA);
  expect(sent.prefix_entry).toEqual({ prefix_hash: "a".repeat(64) });
});

test("still-oversized reports shed response and selector texts but keep metadata", () => {
  const body = boundedIngestBody(payload(), 500);
  const sent = JSON.parse(body);
  expect(sent.client_request_json).toBeNull();
  expect(sent.client_request_format).toBeNull();
  expect(sent.client_response_json).toBeNull();
  expect(sent.selector.prompt_json).toBeNull();
  expect(sent.selector.output_text).toBeNull();
  // Usage, identity, and prefix state always land.
  expect(sent.selector.selector_model).toBe("openai/gpt-5.6-luna");
  expect(sent.selector.usage).toEqual({ input_tokens: 12, pricing_known: true });
  expect(sent.status).toBe("completed");
  expect(sent.request_metadata).toEqual(REQUEST_METADATA);
  expect(sent.prefix_entry).toEqual({ prefix_hash: "a".repeat(64) });
});

function payload(): Record<string, unknown> {
  return {
    request_id: "req-1",
    status: "completed",
    prefix_match_depth: 2,
    request_metadata: REQUEST_METADATA,
    client_request_json: "r".repeat(400),
    client_request_format: "interaction_request_v1",
    client_response_json: "p".repeat(120),
    selector: {
      selector_model: "openai/gpt-5.6-luna",
      prompt_json: "s".repeat(120),
      output_text: "o".repeat(60),
      usage: { input_tokens: 12, pricing_known: true },
    },
    prefix_entry: { prefix_hash: "a".repeat(64) },
  };
}

test("subscription usage reaches the control plane at most once a minute per subscription", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL ??= "http://backend.test";
  process.env.DARI_ROUTING_INTERNAL_TOKEN ??= "internal-token";
  const sent: Array<{ url: string; body: unknown }> = [];
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    sent.push({ url: String(input), body: JSON.parse(String(init?.body)) });
    return new Response(null, { status: 204 });
  }) as typeof fetch;
  const resetsAt = new Date("2026-11-11T03:00:00.000Z");
  const report = (utilization: number) => ({
    userId: "usr_1",
    credentialId: "cred_usage_throttle",
    usage: { utilization, resetsAt, windows: [{ minutes: 300, utilization, resetsAt }] },
  });

  await recordSubscriptionUsage(report(0.4), 1_000);
  await recordSubscriptionUsage(report(0.5), 30_000);
  await recordSubscriptionUsage(report(0.6), 61_000);

  expect(sent.map((call) => call.url.endsWith("/internal/routing/subscriptions/usage"))).toEqual([true, true]);
  expect(sent.map((call) => call.body)).toEqual([0.4, 0.6].map((utilization) => ({
    user_id: "usr_1",
    credential_id: "cred_usage_throttle",
    utilization,
    resets_at: "2026-11-11T03:00:00.000Z",
    windows: [{ minutes: 300, utilization, resets_at: "2026-11-11T03:00:00.000Z" }],
  })));

  // A Dari Link grant's report is always sent, with its grant, so the grant
  // is charged against its budget.
  sent.length = 0;
  await recordSubscriptionUsage({ ...report(0.7), linkGrantId: "lgr_1" }, 62_000);
  expect(sent.map((call) => (call.body as { link_grant_id?: string }).link_grant_id)).toEqual(["lgr_1"]);
});
