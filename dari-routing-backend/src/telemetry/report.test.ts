import { expect, test } from "bun:test";

import { boundedIngestBody, leaseCountdownForPrefix } from "./report";

test("lease countdown starts only when the granting turn served the leased pair", () => {
  const lease = {
    selectedModel: "openai/gpt-test",
    reasoningEffort: "medium" as const,
    reason: "Policy leased openai/gpt-test/medium for 10 turns.",
    leaseTurnsRemaining: 9,
  };
  const previous = {
    selectedModel: "fireworks/other",
    reasoningEffort: "off" as const,
    reason: "speculative",
  };

  // Non-speculative grant: the granting turn served the pair, countdown ran.
  expect(leaseCountdownForPrefix({ served: lease, next: null })).toBe(9);
  // Speculative kept the same pair: countdown ran.
  expect(leaseCountdownForPrefix({ served: lease, next: lease })).toBe(9);
  // Speculative switch served the previous pair: the commitment has not
  // started, so the granted turn is credited back.
  expect(leaseCountdownForPrefix({ served: previous, next: lease })).toBe(10);
  // Held turns carry their own countdown.
  expect(
    leaseCountdownForPrefix({
      served: { ...lease, leaseTurnsRemaining: 3 },
      next: null,
    }),
  ).toBe(3);
  // Per-turn decisions store nothing.
  expect(leaseCountdownForPrefix({ served: previous, next: null })).toBeNull();
  // A completed fallback broke the grant: no countdown survives, speculative
  // crediting included.
  expect(
    leaseCountdownForPrefix({ served: previous, next: lease, fallbackServed: true }),
  ).toBeNull();
  expect(
    leaseCountdownForPrefix({ served: lease, next: null, fallbackServed: true }),
  ).toBeNull();
});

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
