import { expect, test } from "bun:test";

import type {
  InteractionOutput,
  InteractionRequest,
  ProviderIdentity,
} from "../interaction/types";
import {
  boundedIngestBody,
} from "./report";
import { buildCompletedPrefixHit } from "./prefix_state";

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

test("divergent replies to the same opening prompt keep distinct identity hashes", () => {
  const source: ProviderIdentity = {
    provider: "openai",
    api: "openai-responses",
    model: "gpt-4.1-mini",
  };
  const request: InteractionRequest = {
    sourceProtocol: "openai_chat",
    items: [{
      type: "message",
      role: "user",
      content: [{ type: "text", text: "Fix the tests." }],
      contentShape: "string",
    }],
    tools: [],
    generation: {},
    stream: false,
  };
  const output = (text: string): InteractionOutput => ({
    createdAtMs: 1,
    source,
    items: [{
      type: "message",
      role: "assistant",
      content: [{ type: "text", text }],
      contentShape: "string",
      source,
    }],
    usage: {
      input: 10,
      output: 2,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 12,
      cost: {
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        total: 0,
      },
    },
    stopReason: "stop",
  });
  const hit = (text: string) =>
    buildCompletedPrefixHit({
      request,
      output: output(text),
      model: "openai/gpt-4.1-mini",
      nextModel: null,
      nextReasoningEffort: null,
      reasoningBucket: null,
      leaseTurnsRemaining: null,
      reason: null,
      chain: ["input-hash"],
      looseChain: ["loose-input-hash"],
      target: source,
      conversationId: "conversation",
      leaseDepth: 1,
      providerBlockDepth: 1,
      fingerprints: {
        tool_choice_fp: "tool-choice",
        response_format_fp: "response-format",
      },
      usage: output(text).usage,
      benchmarkReplayDepth: 0,
    });

  const first = hit("Use the unit-test fixture.");
  const second = hit("Replace the integration stub.");

  expect(first?.hash).not.toBe(second?.hash);
  expect(first?.loose_hash).not.toBe(second?.loose_hash);
  expect(first?.message_depth).toBe(2);
  expect(first?.prompt_anchor_depth).toBe(1);
});
