import { expect, test } from "bun:test";

import type { LeaseStore, RouterLease } from "@mupt-ai/dari-router";
import type { RequestRecord } from "@mupt-ai/dari-gateway/platform/platform";

import { compareRouterSelection } from "./router_shadow";

function memoryStore(): LeaseStore {
  const values = new Map<string, RouterLease>();
  return {
    get: (key) => values.get(key),
    set: (key, value) => {
      values.set(key, value);
    },
    delete: (key) => {
      values.delete(key);
    },
    pruneExpired: () => undefined,
  };
}

type Turn = {
  source: string;
  served: [string, string];
  next?: [string, string];
  leaseTurns?: number;
  model?: string;
  effort?: string;
  pinKey?: string;
  // Completed assistant turns in the request's history; defaults to the
  // request's index in the conversation.
  position?: number;
  // The pairs the gateway could route this request to; defaults to every
  // enabled pair.
  candidates?: Array<[string, string]>;
};

const ALL_PAIRS: Array<[string, string]> = [
  ["openai/gpt-6-luna", "low"],
  ["openai/gpt-6-luna", "high"],
  ["anthropic/claude-opus-5-5", "medium"],
  ["anthropic/claude-opus-5-5", "high"],
];

function history(position: number) {
  const text = (value: string) => [{ type: "text", text: value }];
  const items: Array<Record<string, unknown>> = [];
  for (let turn = 0; turn < position; turn += 1) {
    items.push(
      { type: "message", role: "user", content: text(`ask ${turn}`), contentShape: "string" },
      { type: "message", role: "assistant", content: text(`reply ${turn}`), contentShape: "string" },
    );
  }
  items.push({ type: "message", role: "user", content: text("ask"), contentShape: "string" });
  return items;
}

function record(turn: Turn, router: Partial<RequestRecord["router"]> = {}, index = 0): RequestRecord {
  return {
    summary: {
      request_id: `req_${index}`,
      router_id: "rtr_1",
      selected_model: turn.served[0],
      selected_reasoning_effort: turn.served[1],
      next_model: turn.next?.[0] ?? null,
      next_reasoning_effort: turn.next?.[1] ?? null,
    },
    row: {
      conversation_id: "conv-1",
      decision_details: {
        decision_source: turn.source,
        ...(turn.leaseTurns === undefined ? {} : { selector_lease_turns: turn.leaseTurns }),
      },
    },
    interaction: {
      model: turn.model ?? "dari/routing",
      items: history(turn.position ?? index),
      ...(turn.effort ? { reasoning: { effort: turn.effort } } : {}),
    },
    candidates: (turn.candidates ?? ALL_PAIRS).map(([model, reasoningEffort]) => ({ model, reasoningEffort })),
    ...(turn.pinKey ? { sessionPinKey: turn.pinKey } : {}),
    router: {
      enabledModels: ["openai/gpt-6-luna", "anthropic/claude-opus-5-5"],
      thinkingLevels: {
        "openai/gpt-6-luna": ["low", "high"],
        "anthropic/claude-opus-5-5": ["medium", "high"],
      },
      defaultThinkingLevels: { "anthropic/claude-opus-5-5": "medium" },
      strict: false,
      speculativeRouting: false,
      sessionPinning: false,
      ...router,
    },
  } as unknown as RequestRecord;
}

async function replay(turns: Turn[], router: Partial<RequestRecord["router"]> = {}) {
  const store = memoryStore();
  const results = [];
  for (const [index, turn] of turns.entries()) {
    results.push(await compareRouterSelection(record(turn, router, index), store));
    // Let background selections (speculation, prefetch) settle.
    await Bun.sleep(1);
  }
  return results;
}

const LUNA: [string, string] = ["openai/gpt-6-luna", "high"];
const OPUS: [string, string] = ["anthropic/claude-opus-5-5", "high"];

test("a per-turn selector's pick is held like the gateway's stateless hold", async () => {
  const results = await replay([
    { source: "selector", served: LUNA },
    { source: "lease_hold", served: LUNA },
    { source: "lease_hold", served: LUNA },
  ]);
  expect(results.map((result) => result?.agree)).toEqual([true, true, true]);
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "lease_hold",
    "lease_hold",
  ]);
});

test("a conversation first seen mid-way holds to the gateway's turn boundary", async () => {
  // The end-to-end divergence: the first request already carries a completed
  // turn, so the gateway's hold ends at turn 10, one request sooner than a
  // request-counted lease would.
  const turns: Turn[] = [{ source: "selector", served: LUNA, position: 1 }];
  for (let position = 2; position <= 9; position += 1) {
    turns.push({ source: "lease_hold", served: LUNA, position });
  }
  turns.push({ source: "speculative_selector", served: LUNA, next: OPUS, position: 10 });
  turns.push({ source: "lease_hold", served: OPUS, position: 11 });
  turns.push({ source: "lease_hold", served: OPUS, position: 12 });
  const results = await replay(turns, { speculativeRouting: true });
  expect(results.map((result) => result?.agree)).toEqual(turns.map(() => true));
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    ...Array.from({ length: 8 }, () => "lease_hold"),
    "speculative",
    "lease_hold",
    "lease_hold",
  ]);
});

test("speculative routers serve the previous decision and adopt the selector's next pick", async () => {
  const results = await replay(
    [
      { source: "selector", served: LUNA, leaseTurns: 1 },
      { source: "speculative_selector", served: LUNA, next: OPUS, leaseTurns: 1 },
      { source: "speculative_selector", served: OPUS, next: OPUS, leaseTurns: 1 },
    ],
    { speculativeRouting: true },
  );
  expect(results.map((result) => result?.agree)).toEqual([true, true, true]);
  expect(results[1]!.router).toMatchObject({ source: "speculative", model: "openai/gpt-6-luna" });
  expect(results[2]!.router).toMatchObject({ source: "speculative", model: "anthropic/claude-opus-5-5" });
});

test("explicit models and session pins agree without a selector answer", async () => {
  const explicit = await replay([
    { source: "explicit_model", served: ["anthropic/claude-opus-5-5", "medium"], model: "dari/model/anthropic/claude-opus-5-5" },
  ]);
  expect(explicit[0]).toMatchObject({ agree: true, router: { source: "explicit_model" } });

  const pinned = await replay(
    [
      { source: "selector", served: OPUS, pinKey: "agent-1" },
      { source: "session_pin", served: OPUS, pinKey: "agent-1" },
    ],
    { sessionPinning: true },
  );
  expect(pinned.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "session_pin",
  ]);
  expect(pinned.every((result) => result?.agree)).toBe(true);
});

test("each subagent keeps its own session pin", async () => {
  const results = await replay(
    [
      { source: "selector", served: OPUS, pinKey: "main", position: 0 },
      { source: "session_pin", served: OPUS, pinKey: "main", position: 1 },
      { source: "selector", served: LUNA, pinKey: "main/agent-1", position: 0 },
      { source: "session_pin", served: LUNA, pinKey: "main/agent-1", position: 1 },
      { source: "auxiliary_request", served: LUNA, position: 0 },
      { source: "session_pin", served: OPUS, pinKey: "main", position: 2 },
      { source: "session_pin", served: LUNA, pinKey: "main/agent-1", position: 2 },
    ],
    { sessionPinning: true },
  );
  expect(results.map((result) => result?.agree)).toEqual(Array.from({ length: 7 }, () => true));
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "session_pin",
    "policy",
    "session_pin",
    "auxiliary",
    "session_pin",
    "session_pin",
  ]);
});

test("a gateway hold the router has no state for is reported as a divergence", async () => {
  const [result] = await replay([{ source: "lease_hold", served: LUNA }]);
  expect(result).toMatchObject({
    agree: false,
    gateway: { model: "openai/gpt-6-luna", source: "lease_hold" },
    router: { error_code: "shadow_no_replay" },
  });
});

test("auxiliary requests match without disturbing the conversation's hold", async () => {
  const results = await replay([
    { source: "selector", served: OPUS, position: 0 },
    { source: "auxiliary_request", served: LUNA, position: 1 },
    { source: "lease_hold", served: OPUS, position: 1 },
    { source: "lease_hold", served: OPUS, position: 2 },
  ]);
  expect(results.every((result) => result?.agree)).toBe(true);
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "auxiliary",
    "lease_hold",
    "lease_hold",
  ]);
});

test("negotiated leases hold, then adopt the gateway's prefetched successor", async () => {
  const results = await replay([
    { source: "selector", served: LUNA, leaseTurns: 3 },
    { source: "lease_hold", served: LUNA },
    { source: "lease_hold", served: LUNA },
    { source: "prefetched_lease", served: OPUS, leaseTurns: 3 },
    { source: "lease_hold", served: OPUS },
    { source: "lease_hold", served: OPUS },
  ]);
  expect(results.every((result) => result?.agree)).toBe(true);
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "lease_hold",
    "lease_hold",
    "prefetched_lease",
    "lease_hold",
    "lease_hold",
  ]);
});

test("a held model pruned from the candidates is reselected, as in the gateway", async () => {
  const withoutLuna: Array<[string, string]> = [["anthropic/claude-opus-5-5", "medium"], ["anthropic/claude-opus-5-5", "high"]];
  const results = await replay([
    { source: "selector", served: LUNA },
    { source: "selector", served: OPUS, candidates: withoutLuna },
    { source: "lease_hold", served: OPUS },
  ]);
  expect(results.every((result) => result?.agree)).toBe(true);
  expect(results.map((result) => result && "source" in result.router ? result.router.source : null)).toEqual([
    "policy",
    "policy",
    "lease_hold",
  ]);
});

test("requests without a served model are not compared", async () => {
  const unserved = record({ source: "selector", served: LUNA });
  unserved.summary.selected_model = null;
  expect(await compareRouterSelection(unserved, memoryStore())).toBeNull();
});
