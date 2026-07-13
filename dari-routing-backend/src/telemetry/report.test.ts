import { expect, test } from "bun:test";

import { boundedIngestBody } from "./report";

function payload(): Record<string, unknown> {
  return {
    request_id: "req-1",
    status: "completed",
    prefix_match_depth: 2,
    client_request_json: "r".repeat(400),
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

test("reports under the cap are sent unchanged", () => {
  const body = boundedIngestBody(payload(), 64 * 1024);
  expect(JSON.parse(body)).toEqual(payload());
});

test("oversized reports shed the request blob first", () => {
  const full = JSON.stringify(payload()).length;
  const body = boundedIngestBody(payload(), full - 1);
  const sent = JSON.parse(body);
  expect(sent.client_request_json).toBeNull();
  // Everything else survives intact.
  expect(sent.client_response_json).toBe("p".repeat(120));
  expect(sent.selector.prompt_json).toBe("s".repeat(120));
  expect(sent.prefix_match_depth).toBe(2);
  expect(sent.prefix_entry).toEqual({ prefix_hash: "a".repeat(64) });
});

test("still-oversized reports shed response and selector texts but keep metadata", () => {
  const body = boundedIngestBody(payload(), 500);
  const sent = JSON.parse(body);
  expect(sent.client_request_json).toBeNull();
  expect(sent.client_response_json).toBeNull();
  expect(sent.selector.prompt_json).toBeNull();
  expect(sent.selector.output_text).toBeNull();
  // Usage, identity, and prefix state always land.
  expect(sent.selector.selector_model).toBe("openai/gpt-5.6-luna");
  expect(sent.selector.usage).toEqual({ input_tokens: 12, pricing_known: true });
  expect(sent.status).toBe("completed");
  expect(sent.prefix_entry).toEqual({ prefix_hash: "a".repeat(64) });
});
