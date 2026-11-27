import { expect, test } from "bun:test";

import { parseRoutingRequestReport, parseUsageCostReport, ReportError } from "./routing_report";

// The gateway's real reports are checked against this contract by every HTTP
// case (server_test_fixture.ts); these pin what it refuses or rewrites.

const report = (overrides: Record<string, unknown> = {}) => ({
  request_id: "req-1",
  organization_id: "org_1",
  router_id: "rtr_1",
  api_key_id: "oak_1",
  attributed_user_id: null,
  received_at: "2026-11-23T10:00:00.000Z",
  stream: false,
  zdr: false,
  status: "completed",
  message_count: 1,
  has_tools: false,
  ...overrides,
});

const attempt = (overrides: Record<string, unknown> = {}) => ({
  provider: "openai",
  model: "openai/gpt-x",
  provider_key_source: "managed",
  role: "primary",
  attempt: 1,
  outcome: "completed",
  provider_pricing_known: false,
  ...overrides,
});

test.each([
  ["an unknown field", { surprise: true }],
  ["a naive timestamp", { received_at: "2026-11-23T10:00:00" }],
  ["an attributed user without a key or Link grant", { api_key_id: null, attributed_user_id: "usr_1" }],
  ["request content without its format", { client_request_json: "{}" }],
  ["billing facts without attempts", { billing_terminal_outcome: "completed" }],
  ["billing facts without completed_at", { billing_terminal_outcome: "completed", billing_provider_attempts: [attempt()] }],
  [
    "a completed request whose last attempt failed",
    { billing_terminal_outcome: "completed", completed_at: "2026-11-23T10:00:01Z", billing_provider_attempts: [attempt({ outcome: "provider_failed" })] },
  ],
  [
    "known pricing without every cost",
    { billing_terminal_outcome: "completed", completed_at: "2026-11-23T10:00:01Z", billing_provider_attempts: [attempt({ provider_pricing_known: true, provider_cost_usd: "1" })] },
  ],
  [
    "a skill load without file-read evidence",
    { tool_skill_events: [{ event_type: "skill_load", capability_id: "s", observed_name: "s", evidence_source: "model_tool_call", ordinal: 0 }] },
  ],
  ["repeated tool result ordinals", { tool_result_observations: [{ tool_call_id: "a", ordinal: 0 }, { tool_call_id: "b", ordinal: 0 }] }],
])("a report with %s is refused", (_name, overrides) => {
  expect(() => parseRoutingRequestReport(report(overrides))).toThrow(ReportError);
});

const metadata = (overrides: Record<string, unknown> = {}) => ({
  schema_version: 1,
  agent_context: { requestClass: "main", agentId: null },
  item_counts: { total: 1, message: 1, reasoning: 0, tool_call: 0, tool_result: 0, hosted_tool_call: 0, hosted_tool_result: 0 },
  message_role_counts: { system: 0, developer: 0, user: 1, assistant: 0 },
  tool_call_counts: { function: 0, custom: 0, hosted: 0 },
  declared_tool_counts: { total: 0, function: 0, custom: 0, hosted: 0 },
  item_content_modality_counts: { text: 1, image: 0 },
  continuation_state_counts: { total: 0, openai_reasoning: 0, anthropic_thinking: 0, anthropic_redacted_thinking: 0 },
  instructions_present: false,
  reasoning_history_present: false,
  prompt_cache_key_present: false,
  user_present: false,
  controls: { reasoning_effort: "low", tool_choice: null },
  ...overrides,
});

test("request metadata is stored as its schema dumps it: defaults filled, nulls dropped", () => {
  const parsed = parseRoutingRequestReport(report({ request_metadata: metadata() }));
  expect(parsed.requestMetadata).toMatchObject({
    agent_context: { requestClass: "main" },
    continuation_state_counts: { google_thought_signatures: 0 },
    controls: { reasoning_effort: "low" },
  });
  expect(parsed.requestMetadata?.agent_context).not.toHaveProperty("agentId");
  expect(parsed.requestMetadata?.controls).not.toHaveProperty("tool_choice");
});

test("request metadata keeps the name of the plan that served the request", () => {
  const parsed = parseRoutingRequestReport(report({ request_metadata: metadata({ subscription_account: "me@example.com" }) }));
  expect(parsed.requestMetadata).toMatchObject({ subscription_account: "me@example.com" });
});

test.each([
  ["a count that disagrees with the report", metadata({ declared_tool_counts: { total: 1, function: 1, custom: 0, hosted: 0 } })],
  ["an inconsistent total", metadata({ item_counts: { total: 2, message: 1, reasoning: 0, tool_call: 0, tool_result: 0, hosted_tool_call: 0, hosted_tool_result: 0 } })],
  ["an unknown schema version", metadata({ schema_version: 2 })],
])("malformed request metadata (%s) is dropped, not the report", (_name, value) => {
  expect(parseRoutingRequestReport(report({ request_metadata: value })).requestMetadata).toBeNull();
});

test("usage that ends before it starts is refused", () => {
  expect(() =>
    parseUsageCostReport({
      organization_id: "org_1",
      router_id: "rtr_1",
      provider: "openai",
      model: "openai/gpt-x",
      provider_request_id: "resp_1",
      input_tokens: 1,
      output_tokens: 1,
      total_cost_usd: "0",
      started_at: "2026-11-23T10:00:01Z",
      ended_at: "2026-11-23T10:00:00Z",
    }),
  ).toThrow(ReportError);
});
